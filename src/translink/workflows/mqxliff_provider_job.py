"""Persisted batch orchestration using only the provider-neutral translation contract."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from translink.core.errors import (
    InjectedCrash,
    InvalidProviderResponse,
    ProviderUnavailable,
    RouteExhausted,
    TerminologyConflictError,
)
from translink.core.models import (
    InlineToken,
    TargetLifecycle,
    TargetRevision,
    TextToken,
    Token,
    TranslationUnit,
)
from translink.job_glossary import JobGlossaryRepository
from translink.providers import (
    ModelRouter,
    RequiredTerm,
    SegmentRequest,
    TranslationBatchRequest,
)
from translink.terminology import (
    SQLiteTermRepository,
    TerminologyContext,
    TerminologyResolution,
    TerminologyService,
    TermMatch,
    terminology_fingerprint,
)
from translink.translation.batching import BatchPlan, BatchPlanner
from translink.translation.mock import MockTranslator
from translink.translation.production_qa import (
    Finding,
    is_pass_through,
    mask_known_literal_tokens,
    production_findings,
    protect_literal_tokens,
    restore_literal_tokens,
)
from translink.workflows.mqxliff_job import MQXLIFFJobWorkflow


@dataclass(frozen=True, slots=True)
class BatchPolicy:
    bulk_route: str = "bulk_translation"
    hard_route: str = "hard_retry"
    max_bulk_attempts: int = 1
    max_total_attempts: int = 2
    schema_revision: str = "translation-schema-v1"
    prompt_revision: str = "translation_prompt_v2_terminology"
    constraints_revision: str = "none"


class MQXLIFFProviderJobWorkflow(MQXLIFFJobWorkflow):
    """Batch checkpointing and retries, while adapter rendering remains unchanged."""

    def __init__(
        self,
        runtime_root: Path,
        router: ModelRouter,
        planner: BatchPlanner,
        policy: BatchPolicy | None = None,
    ) -> None:
        super().__init__(Path(runtime_root), MockTranslator("identity"))
        self.router, self.planner, self.policy = router, planner, policy or BatchPolicy()

    def plan_batches(self, job_id: str, selected_unit_ids: frozenset[str] | None = None) -> tuple:
        job = self.store.get_job(job_id)
        extraction = self._extract(job)
        if selected_unit_ids is not None:
            extraction_units = tuple(
                unit for unit in extraction.units if unit.unit_id in selected_unit_ids
            )
            if len(extraction_units) != len(selected_unit_ids):
                raise ValueError("benchmark selection contains unknown unit IDs")
        else:
            extraction_units = extraction.units
        checkpoints = {unit.adapter_external_id: unit for unit in self.store.units(job_id)}
        pass_through = tuple(unit for unit in extraction_units if _is_pass_through_unit(unit))
        self.store.commit_pass_through_results(
            job_id,
            tuple(
                (
                    checkpoints[unit.external_id].unit_id,
                    _pass_through_execution_fingerprint(unit, job.profile_fingerprint),
                    TargetRevision(
                        unit.source_tokens,
                        "mock",
                        TargetLifecycle.MACHINE_CANDIDATE,
                    ),
                )
                for unit in pass_through
            ),
        )
        extraction_units = tuple(
            unit for unit in extraction_units if not _is_pass_through_unit(unit)
        )
        route = self.router.resolve(self.policy.bulk_route)
        plans = self.planner.plan(extraction_units, route.revision)
        unit_by_id = {unit.unit_id: unit for unit in extraction_units}
        service = self._terminology_service(job)
        resolutions = {
            unit.unit_id: service.resolve(_source_text(unit)) for unit in extraction_units
        }
        _raise_conflicts(resolutions.values())
        persisted = self.store.persist_batches(
            job_id,
            tuple(
                (
                    plan.ordinal,
                    plan.fingerprint,
                    _batch_execution_fingerprint(
                        plan,
                        tuple(unit_by_id[unit_id] for unit_id in plan.unit_ids),
                        job.profile_fingerprint,
                        route.revision,
                        self.policy,
                        _combined_terminology_fingerprint(
                            tuple(resolutions[unit_id] for unit_id in plan.unit_ids)
                        ),
                    ),
                    self.policy.bulk_route,
                    route.revision,
                    tuple(unit_by_id[unit_id].external_id for unit_id in plan.unit_ids),
                    _combined_terminology_fingerprint(
                        tuple(resolutions[unit_id] for unit_id in plan.unit_ids)
                    ),
                    tuple(
                        sorted(
                            {
                                term_id
                                for unit_id in plan.unit_ids
                                for term_id in resolutions[unit_id].term_ids
                            }
                        )
                    ),
                    self.policy.prompt_revision,
                )
                for plan in plans
            ),
        )
        return persisted

    def process_batched_job(
        self,
        job_id: str,
        *,
        crash_before_commit_ordinal: int | None = None,
        crash_after_commit_ordinal: int | None = None,
    ) -> int:
        if self.store.get_job(job_id).state == "REVIEW_REQUIRED":
            raise RouteExhausted("job requires review after deterministic QA failure")
        if not self.store.units(job_id):
            self.extract_job(job_id)
        if not self.store.batches(job_id):
            self.plan_batches(job_id)
        self.store.recover_stale_batches(job_id)
        if self.store.get_job(job_id).state == "EXTRACTED":
            self.store.transition_job(job_id, "PROCESSING", "provider batch processing started")
        extraction = self._extract(self.store.get_job(job_id))
        job = self.store.get_job(job_id)
        service = self._terminology_service(job)
        by_external = {unit.external_id: unit for unit in extraction.units}
        checkpoints = {unit.adapter_external_id: unit for unit in self.store.units(job_id)}
        self._validate_planned_terminology(job_id, by_external, checkpoints, service)
        completed = 0
        for batch in self.store.batches(job_id):
            if batch["state"] in {"RESULT_DURABLE", "QA_PASSED"}:
                continue
            attempts = [
                a for a in self.store.batch_attempts(job_id) if a["batch_id"] == batch["batch_id"]
            ]
            if len(attempts) >= self.policy.max_total_attempts:
                raise RouteExhausted(f"batch {batch['ordinal']} exhausted retry policy")
            route_name = (
                self.policy.bulk_route
                if len(attempts) < self.policy.max_bulk_attempts
                else self.policy.hard_route
            )
            route = self.router.resolve(route_name)
            attempt_id = self.store.start_batch_attempt(
                batch["batch_id"], self.session_id, route_name, route.revision
            )
            external_ids = [
                next(key for key, value in checkpoints.items() if value.unit_id == unit_id)
                for unit_id in self.store.batch_unit_ids(batch["batch_id"])
            ]
            units = tuple(by_external[external_id] for external_id in external_ids)
            request = self._request(job, batch, route.revision, units, service)
            try:
                response = route.provider.translate(request)
                targets, qa_findings = _validate_response(request, response, units, service)
            except ProviderUnavailable as exc:
                self.store.fail_batch_attempt(
                    batch["batch_id"], attempt_id, "TRANSIENT_PROVIDER_FAILURE", str(exc), True
                )
                if len(attempts) + 1 >= self.policy.max_total_attempts:
                    raise RouteExhausted(
                        f"batch {batch['ordinal']} exhausted retry policy"
                    ) from exc
                return completed + self.process_batched_job(job_id)
            except InvalidProviderResponse as exc:
                self.store.fail_batch_attempt(
                    batch["batch_id"], attempt_id, "INVALID_STRUCTURED_RESPONSE", str(exc), True
                )
                if len(attempts) + 1 >= self.policy.max_total_attempts:
                    raise RouteExhausted(
                        f"batch {batch['ordinal']} exhausted retry policy"
                    ) from exc
                return completed + self.process_batched_job(job_id)
            if qa_findings:
                findings_by_external: dict[str, list[Finding]] = {}
                for external_id, finding in qa_findings:
                    findings_by_external.setdefault(external_id, []).append(finding)
                # A rejected model batch has no active result. Preserve every
                # structurally valid candidate in the one customer-facing queue:
                # unaffected siblings are explicitly accept-able, while failed
                # units retain their deterministic finding evidence.
                for unit, target in zip(units, targets, strict=True):
                    self.store.create_review_item(
                        job_id,
                        checkpoints[unit.external_id].unit_id,
                        target,
                        _unit_execution_fingerprint(
                            unit,
                            job.profile_fingerprint,
                            batch["route_revision"],
                            self.policy,
                            service.resolve(_source_text(unit)).fingerprint,
                        ),
                        tuple(
                            (finding.code, finding.severity, finding.detail)
                            for finding in findings_by_external.get(unit.external_id, ())
                        ),
                    )
                retryable = len(attempts) + 1 < self.policy.max_total_attempts
                persisted_findings = tuple(
                    (
                        checkpoints[external_id].unit_id,
                        finding.code,
                        finding.severity,
                        finding.detail,
                    )
                    for external_id, finding in qa_findings
                )
                self.store.reject_batch_candidate(
                    batch["batch_id"],
                    attempt_id,
                    persisted_findings,
                    _usage_record(route.provider.provider_id, route_name, units, targets, response),
                    retryable=retryable,
                )
                if not retryable:
                    self.store.mark_job_review_required(
                        job_id, "deterministic translation QA exhausted retry policy"
                    )
                    raise RouteExhausted(
                        f"batch {batch['ordinal']} requires review after deterministic QA"
                    )
                return completed + self.process_batched_job(job_id)
            if crash_before_commit_ordinal == batch["ordinal"]:
                raise InjectedCrash("injected crash after provider response before batch commit")
            result_rows = tuple(
                (
                    checkpoints[unit.external_id].unit_id,
                    _unit_execution_fingerprint(
                        unit,
                        self.store.get_job(job_id).profile_fingerprint,
                        batch["route_revision"],
                        self.policy,
                        service.resolve(_source_text(unit)).fingerprint,
                    ),
                    target,
                )
                for unit, target in zip(units, targets, strict=True)
            )
            self.store.commit_batch_results(
                batch["batch_id"],
                attempt_id,
                result_rows,
                _usage_record(route.provider.provider_id, route_name, units, targets, response),
            )
            completed += 1
            if crash_after_commit_ordinal == batch["ordinal"]:
                raise InjectedCrash("injected crash after durable batch commit")
        return completed

    def render_and_validate_batched_job(self, job_id: str):
        self.process_batched_job(job_id)
        job = self.store.get_job(job_id)
        if job.state == "PROCESSING":
            self.store.transition_job(job_id, "RENDERING", "all batch results durable")
        output = self._existing_or_render_provider(job_id)
        source = self._source_bytes(job)
        validation = self.adapter.validate_round_trip(source, output, self._extract(job))
        if not validation.passed:
            from translink.core.errors import CheckpointError

            raise CheckpointError("provider rendered artifact failed round-trip validation")
        self.store.mark_units_qa_passed(job_id)
        self.store.complete_job(job_id)
        return self.store.get_job(job_id)

    def _request(
        self,
        job,
        batch,
        route_revision: str,
        units: tuple[TranslationUnit, ...],
        service: TerminologyService | None = None,
    ) -> TranslationBatchRequest:
        service = service or self._terminology_service(job)
        resolutions = tuple(service.resolve(_source_text(unit)) for unit in units)
        _raise_conflicts(resolutions)
        fingerprint = _combined_terminology_fingerprint(resolutions)
        if fingerprint != batch["terminology_fingerprint"]:
            raise TerminologyConflictError("effective terminology changed after batch planning")
        matches = {
            match.term.term_id: match for resolution in resolutions for match in resolution.matches
        }
        terms = tuple(
            RequiredTerm(
                match.term.term_id,
                match.term.source_term,
                match.term.approved_target,
                str(match.term.scope),
            )
            for match in sorted(matches.values(), key=lambda value: value.term.term_id)
        )
        segments = []
        for unit in units:
            masked_source, literals = protect_literal_tokens(unit.source_tokens)
            masked_protected = mask_known_literal_tokens(_protected(unit), literals)
            masked_seed = masked_protected
            segments.append(
                SegmentRequest(unit.unit_id, masked_source, masked_protected, masked_seed)
            )
        return TranslationBatchRequest(
            str(uuid.uuid4()),
            batch["batch_id"],
            units[0].language_pair,
            tuple(segments),
            (),
            route_revision,
            self.policy.schema_revision,
            self.policy.constraints_revision,
            terms,
            self.policy.prompt_revision,
        )

    def _terminology_service(self, job) -> TerminologyService:
        return TerminologyService(
            SQLiteTermRepository(self.store),
            TerminologyContext(
                job.source_language,
                job.target_language,
                job.project_id,
                job.client_id,
                job.domain,
            ),
            JobGlossaryRepository(self.store).mandatory_entries(job.job_id),
        )

    def _validate_planned_terminology(
        self, job_id: str, by_external, checkpoints, service: TerminologyService
    ) -> None:
        external_by_internal = {
            record.unit_id: external for external, record in checkpoints.items()
        }
        for batch in self.store.batches(job_id):
            units = tuple(
                by_external[external_by_internal[unit_id]]
                for unit_id in self.store.batch_unit_ids(batch["batch_id"])
            )
            resolutions = tuple(service.resolve(_source_text(unit)) for unit in units)
            _raise_conflicts(resolutions)
            if _combined_terminology_fingerprint(resolutions) != batch["terminology_fingerprint"]:
                raise TerminologyConflictError(
                    "effective terminology changed since persisted batch planning"
                )

    def _existing_or_render_provider(self, job_id: str) -> bytes:
        job = self.store.get_job(job_id)
        if job.output_artifact_id:
            artifact = self.store.get_artifact(job.output_artifact_id)
            if self.artifacts.exists_verified(artifact.content_sha256, artifact.byte_size):
                return self.artifacts.read_verified(artifact.content_sha256, artifact.byte_size)
        extraction = self._extract(job)
        checkpoints = {unit.adapter_external_id: unit for unit in self.store.units(job_id)}
        replacements = []
        route = self.router.resolve(self.policy.bulk_route)
        service = self._terminology_service(job)
        for unit in extraction.units:
            if _is_pass_through_unit(unit):
                fingerprint = _pass_through_execution_fingerprint(unit, job.profile_fingerprint)
                result = self.store.reusable_result(
                    checkpoints[unit.external_id].unit_id, fingerprint
                )
                if result is None:
                    raise RouteExhausted(
                        f"pass-through unit {unit.external_id} lacks a durable result"
                    )
                replacements.append(replace(unit, target=result))
                continue
            resolution = service.resolve(_source_text(unit))
            _raise_conflicts((resolution,))
            result = self.store.reusable_result(
                checkpoints[unit.external_id].unit_id,
                _unit_execution_fingerprint(
                    unit,
                    job.profile_fingerprint,
                    route.revision,
                    self.policy,
                    resolution.fingerprint,
                ),
            )
            if result is None:
                raise RouteExhausted(f"unit {unit.external_id} lacks a durable provider result")
            replacements.append(replace(unit, target=result))
        rendered = self.adapter.render(extraction, tuple(replacements))
        stored = self.artifacts.store_bytes(rendered)
        output = self.store.register_artifact(
            role="rendered",
            content_sha256=stored.content_sha256,
            byte_size=stored.byte_size,
            storage_path=stored.path,
            original_filename=f"{job_id}.mqxliff",
            detected_format="mqxliff",
            parent_artifact_id=job.source_artifact_id,
        )
        self.store.link_output_artifact(job_id, output.artifact_id)
        return rendered


def _protected(unit: TranslationUnit) -> tuple[Token, ...]:
    return (
        unit.source_tokens
        if unit.target.lifecycle in {TargetLifecycle.ABSENT, TargetLifecycle.EMPTY}
        else unit.target.tokens
    )


def _seed(unit: TranslationUnit) -> tuple[Token, ...]:
    return _protected(unit)


def _validate_response(
    request,
    response,
    units: tuple[TranslationUnit, ...],
    terminology: TerminologyService,
) -> tuple[tuple[TargetRevision, ...], tuple[tuple[str, Finding], ...]]:
    if response.request_id != request.request_id or response.batch_id != request.batch_id:
        raise InvalidProviderResponse("response request or batch identity mismatch")
    expected = {segment.unit_id: segment for segment in request.segments}
    actual_ids = [result.unit_id for result in response.results]
    if len(actual_ids) != len(set(actual_ids)) or set(actual_ids) != set(expected):
        raise InvalidProviderResponse("response unit IDs are missing, duplicate or unknown")
    targets = []
    findings: list[tuple[str, Finding]] = []
    for unit in units:
        result = next(result for result in response.results if result.unit_id == unit.unit_id)
        if not result.target_tokens:
            raise InvalidProviderResponse("response target is empty")
        if _signature(_inline(_protected(unit))) != _signature(_inline(result.target_tokens)):
            raise InvalidProviderResponse("response protected placeholders changed")
        if _invalid_pairs(_inline(result.target_tokens)):
            raise InvalidProviderResponse("response paired placeholders are invalid")
        _, literals = protect_literal_tokens(unit.source_tokens)
        restored_tokens, literal_findings = restore_literal_tokens(result.target_tokens, literals)
        findings.extend((unit.external_id, finding) for finding in literal_findings)
        source_text = _source_text(unit)
        target_text = "".join(
            token.text for token in restored_tokens if isinstance(token, TextToken)
        )
        resolution = terminology.resolve(_source_text(unit))
        findings.extend(
            (unit.external_id, finding)
            for finding in production_findings(source_text, target_text, resolution.matches)
        )
        targets.append(TargetRevision(restored_tokens, "mock", TargetLifecycle.MACHINE_CANDIDATE))
    return tuple(targets), tuple(findings)


def _inline(tokens: tuple[Token, ...]) -> tuple[InlineToken, ...]:
    return tuple(token for token in tokens if isinstance(token, InlineToken))


def _signature(tokens: tuple[InlineToken, ...]) -> tuple[tuple[str, str | None], ...]:
    return tuple((token.kind, token.pair_id) for token in tokens)


def _invalid_pairs(tokens: tuple[InlineToken, ...]) -> bool:
    open_ids: dict[str, int] = {}
    for token in tokens:
        if token.kind == "bpt":
            if token.pair_id is None:
                return True
            open_ids[token.pair_id] = open_ids.get(token.pair_id, 0) + 1
        if token.kind == "ept":
            if token.pair_id is None or open_ids.get(token.pair_id, 0) == 0:
                return True
            open_ids[token.pair_id] -= 1
    return any(open_ids.values())


def _unit_execution_fingerprint(
    unit: TranslationUnit,
    profile: str,
    route_revision: str,
    policy: BatchPolicy,
    terminology: str,
) -> str:
    return sha256(
        "\x1f".join(
            (
                unit.source_fingerprint,
                unit.language_pair.source,
                unit.language_pair.target,
                profile,
                route_revision,
                policy.schema_revision,
                policy.prompt_revision,
                policy.constraints_revision,
                terminology,
            )
        ).encode()
    ).hexdigest()


def _batch_execution_fingerprint(
    plan: BatchPlan,
    units: tuple[TranslationUnit, ...],
    profile: str,
    route: str,
    policy: BatchPolicy,
    terminology: str,
) -> str:
    return sha256(
        "\x1f".join(
            (
                plan.fingerprint,
                profile,
                route,
                policy.schema_revision,
                policy.prompt_revision,
                policy.constraints_revision,
                terminology,
                *(unit.source_fingerprint for unit in units),
            )
        ).encode()
    ).hexdigest()


def _source_text(unit: TranslationUnit) -> str:
    return "".join(token.text for token in unit.source_tokens if isinstance(token, TextToken))


def _combined_terminology_fingerprint(
    resolutions: tuple[TerminologyResolution, ...],
) -> str:
    matches: dict[str, TermMatch] = {
        match.term.term_id: match for resolution in resolutions for match in resolution.matches
    }
    return terminology_fingerprint(tuple(matches[key] for key in sorted(matches)))


def _raise_conflicts(resolutions) -> None:
    conflicts = [conflict for resolution in resolutions for conflict in resolution.conflicts]
    if conflicts:
        term_ids = sorted({term_id for conflict in conflicts for term_id in conflict.term_ids})
        raise TerminologyConflictError("conflicting approved terminology: " + ",".join(term_ids))


def _is_pass_through_unit(unit: TranslationUnit) -> bool:
    return not any(
        isinstance(token, InlineToken) for token in unit.source_tokens
    ) and is_pass_through(_source_text(unit))


def _pass_through_execution_fingerprint(unit: TranslationUnit, profile: str) -> str:
    return sha256(
        "\x1f".join(
            (
                unit.source_fingerprint,
                unit.language_pair.source,
                unit.language_pair.target,
                profile,
                "pass-through-v1",
            )
        ).encode()
    ).hexdigest()


def _usage_record(provider_id, route_name, units, targets, response):
    usage = response.usage
    return (
        provider_id,
        route_name,
        len(units),
        len(targets),
        usage.estimated_input_tokens,
        usage.estimated_output_tokens,
        usage.reported_input_tokens,
        usage.reported_output_tokens,
        usage.estimated_cost,
        usage.actual_cost,
        usage.currency,
        usage.pricing_revision,
    )
