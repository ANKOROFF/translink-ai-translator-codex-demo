"""One-process MVP application service for intake, translation and publication."""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from translink.adapters.mqxliff import MQXLIFFAdapter
from translink.artifacts import ArtifactStore
from translink.core.errors import RouteExhausted
from translink.core.models import (
    InlineToken,
    LanguagePair,
    TargetLifecycle,
    TargetRevision,
    TextToken,
    token_fingerprint,
)
from translink.job_glossary import JobGlossaryService, JobGlossarySource, SourceGlossaryUnit
from translink.persistence import LocalExecutionStore
from translink.persistence.sqlite import _target_from_json
from translink.providers import ModelRouter, SegmentRequest, TranslationBatchRequest
from translink.terminology import SQLiteTermRepository, TerminologyContext, TerminologyService
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.translation.production_qa import is_pass_through, production_findings
from translink.workflows.mqxliff_provider_job import BatchPolicy, MQXLIFFProviderJobWorkflow

from .documents import MvpDocument, detect_adapter
from .tasks import InterpretedTask
from .workspace import MvpWorkspace


@dataclass(frozen=True, slots=True)
class MvpJobStatus:
    job_id: str
    state: str
    stage: str
    current: int
    total: int
    output_filename: str | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewItem:
    review_item_id: str
    unit_id: str
    source: str
    candidate: str
    findings: tuple[tuple[str, str, str], ...]
    can_accept: bool


@dataclass(frozen=True, slots=True)
class _ReviewUnit:
    unit_id: str
    source: str


class MvpJobService:
    """Uses the established provider contract without exposing formats to providers."""

    def __init__(self, workspace: MvpWorkspace, router: ModelRouter) -> None:
        self.workspace = workspace
        self.router = router
        self.store = LocalExecutionStore(workspace.data)
        self.artifacts = ArtifactStore(workspace.data)
        self._documents: dict[str, MvpDocument] = {}

    def close(self) -> None:
        self.store.close()

    def upload(self, source: Path) -> Path:
        destination = self.workspace.input / f"{uuid.uuid4()}_{source.name}"
        shutil.copy2(source, destination)
        return destination

    def create_job(
        self,
        task: InterpretedTask,
        source: Path,
        *,
        glossary: Path | None = None,
        template: Path | None = None,
        export_job_glossary: bool = True,
        project_id: str | None = None,
        client_id: str | None = None,
        domain: str | None = None,
    ) -> str:
        if source.suffix.casefold() == ".mqxliff":
            if template is not None:
                raise ValueError(
                    "MQXLIFF template output is not supported; use the native MQXLIFF result"
                )
            workflow = MQXLIFFProviderJobWorkflow(
                self.workspace.data, self.router, BatchPlanner(), BatchPolicy(max_total_attempts=1)
            )
            try:
                artifact_id = workflow.register_source(source)
                job_id = workflow.create_job(
                    artifact_id,
                    profile_fingerprint="mvp-ui-v1",
                    project_id=project_id,
                    client_id=client_id,
                    domain=domain,
                )
                workflow.extract_job(job_id, glossary)
            finally:
                workflow.store.close()
            self._progress(job_id, "Готово к переводу", 0, len(self.store.units(job_id)))
            return job_id
        adapter = detect_adapter(source)
        document = adapter.extract(source)
        stored = self.artifacts.import_file(source)
        artifact = self.store.register_artifact(
            role="source",
            content_sha256=stored.content_sha256,
            byte_size=stored.byte_size,
            storage_path=stored.path,
            original_filename=source.name,
            detected_format=adapter.adapter_id,
        )
        job = self.store.create_job(
            artifact.artifact_id,
            task.source_language,
            task.target_language,
            "mvp-ui-v1",
            project_id,
            client_id,
            domain,
            workflow_type="mvp_translation",
        )
        self._documents[job.job_id] = document
        self.store.persist_units(
            job.job_id,
            tuple(
                (
                    unit.unit_id,
                    token_fingerprint((TextToken(unit.source),)),
                    token_fingerprint((TextToken(unit.source),)),
                    index,
                )
                for index, unit in enumerate(document.units)
            ),
        )
        source_glossary = JobGlossarySource(
            artifact.artifact_id,
            source.name,
            tuple(SourceGlossaryUnit(unit.location, unit.source) for unit in document.units),
        )
        glossary_service = JobGlossaryService(self.store, self.artifacts)
        glossary_service.prepare(job.job_id, (source_glossary,), glossary)
        if export_job_glossary:
            glossary_path = self.workspace.output / f"{source.stem}_job_glossary.xlsx"
            glossary_service.export_xlsx(job.job_id, glossary_path)
        if template is not None:
            template_stored = self.artifacts.import_file(template)
            template_artifact = self.store.register_artifact(
                role="template",
                content_sha256=template_stored.content_sha256,
                byte_size=template_stored.byte_size,
                storage_path=template_stored.path,
                original_filename=template.name,
                detected_format="docx",
            )
            self.store.link_job_artifact(job.job_id, "template", template_artifact.artifact_id)
        self.store.transition_job(
            job.job_id, "EXTRACTED", "MVP document extracted and glossary prepared"
        )
        self._progress(job.job_id, "Готово к переводу", 0, len(document.units))
        return job.job_id

    def run(self, job_id: str) -> MvpJobStatus:
        job = self.store.get_job(job_id)
        workflow_type = self.store.connection.execute(
            "SELECT workflow_type FROM jobs WHERE job_id=?", (job_id,)
        ).fetchone()[0]
        if workflow_type == "mqxliff_translation":
            return self._run_mqxliff(job_id)
        if job.state == "REVIEW_REQUIRED":
            raise ValueError("Resolve review items before continuing the job")
        document = self._document(job_id)
        if job.state == "EXTRACTED":
            self.store.transition_job(job_id, "PROCESSING", "MVP provider processing started")
        checkpoints = {record.adapter_external_id: record for record in self.store.units(job_id)}
        terms = TerminologyService(
            SQLiteTermRepository(self.store),
            TerminologyContext(
                job.source_language, job.target_language, job.project_id, job.client_id, job.domain
            ),
            (),
        )
        route = self.router.resolve("bulk_translation")
        targets: dict[str, str] = {}
        pending = []
        for unit in document.units:
            durable = self.store.latest_result(checkpoints[unit.unit_id].unit_id)
            if durable is not None:
                targets[unit.unit_id] = _text(durable)
                continue
            if is_pass_through(unit.source):
                target = TargetRevision(
                    (TextToken(unit.source),), "mock", TargetLifecycle.MACHINE_CANDIDATE
                )
                execution = _execution(unit.source, job.profile_fingerprint, route.revision)
                self.store.commit_pass_through_results(
                    job_id, ((checkpoints[unit.unit_id].unit_id, execution, target),)
                )
                targets[unit.unit_id] = unit.source
                continue
            pending.append(unit)
        planner = BatchPlanner(BatchPlannerConfig(max_units=10, max_estimated_tokens=2000))
        canonical = tuple(
            _canonical(unit, job.source_language, job.target_language, index)
            for index, unit in enumerate(pending)
        )
        plans = planner.plan(canonical, route.revision)
        total = len(document.units)
        for plan in plans:
            selected = tuple(unit for unit in pending if unit.unit_id in plan.unit_ids)
            requests = []
            for unit in selected:
                resolution = terms.resolve(unit.source)
                requests.append(
                    SegmentRequest(
                        unit.unit_id, (TextToken(unit.source),), (), (TextToken(unit.source),)
                    )
                )
                if resolution.conflicts:
                    raise ValueError("Unresolved approved terminology conflict")
            request = TranslationBatchRequest(
                str(uuid.uuid4()),
                f"mvp-{job_id}-{plan.ordinal}",
                LanguagePair(job.source_language, job.target_language),
                tuple(requests),
                (),
                route.revision,
                "translation-schema-v1",
                prompt_revision="translation_prompt_v2_terminology",
            )
            response = route.provider.translate(request)
            if response.request_id != request.request_id or {
                result.unit_id for result in response.results
            } != {unit.unit_id for unit in selected}:
                raise ValueError("Provider returned an invalid structured result")
            for unit in selected:
                response_item = next(
                    item for item in response.results if item.unit_id == unit.unit_id
                )
                value = "".join(
                    token.text
                    for token in response_item.target_tokens
                    if isinstance(token, TextToken)
                )
                findings = production_findings(
                    unit.source, value, terms.resolve(unit.source).matches
                )
                if findings:
                    execution = _execution(unit.source, job.profile_fingerprint, route.revision)
                    attempt = self.store.start_attempt(
                        checkpoints[unit.unit_id].unit_id, job_id, execution, str(uuid.uuid4())
                    )
                    self.store.reject_attempt(attempt, "DETERMINISTIC_QA_FAILURE")
                    self.store.create_review_item(
                        job_id,
                        checkpoints[unit.unit_id].unit_id,
                        TargetRevision(
                            response_item.target_tokens, "mock", TargetLifecycle.MACHINE_CANDIDATE
                        ),
                        execution,
                        tuple(
                            (finding.code, finding.severity, finding.detail) for finding in findings
                        ),
                    )
                    self.store.transition_job(
                        job_id, "REVIEW_REQUIRED", "deterministic MVP QA requires review"
                    )
                    self._progress(
                        job_id,
                        "Требуется проверка",
                        len(targets),
                        total,
                        ", ".join(f.code for f in findings),
                    )
                    return self.status(job_id)
                attempt = self.store.start_attempt(
                    checkpoints[unit.unit_id].unit_id,
                    job_id,
                    _execution(unit.source, job.profile_fingerprint, route.revision),
                    str(uuid.uuid4()),
                )
                target = TargetRevision(
                    response_item.target_tokens, "mock", TargetLifecycle.MACHINE_CANDIDATE
                )
                self.store.commit_result(
                    checkpoints[unit.unit_id].unit_id,
                    attempt,
                    _execution(unit.source, job.profile_fingerprint, route.revision),
                    target,
                )
                targets[unit.unit_id] = value
            self._progress(job_id, "Перевод", len(targets), total)
        self.store.transition_job(job_id, "RENDERING", "MVP document render started")
        output = self._render(job_id, document, targets)
        self.store.transition_job(job_id, "VALIDATING_OUTPUT", "MVP output rendered")
        self.store.mark_units_qa_passed(job_id)
        self.store.complete_job(job_id)
        self._progress(job_id, "Готово", total, total, output.name)
        return self.status(job_id)

    def review_items(self, job_id: str) -> tuple[ReviewItem, ...]:
        if self._workflow_type(job_id) == "mqxliff_translation":
            source_by_external = {
                unit.external_id: "".join(
                    token.text for token in unit.source_tokens if isinstance(token, TextToken)
                )
                for unit in self._mq_extraction(job_id).units
            }
        else:
            document = self._document(job_id)
            source_by_external = {unit.unit_id: unit.source for unit in document.units}
        external_by_internal = {
            unit.unit_id: unit.adapter_external_id for unit in self.store.units(job_id)
        }
        result = []
        for row in self.store.review_items(job_id):
            findings = tuple(tuple(value) for value in json.loads(row["findings_json"]))
            codes = {finding[0] for finding in findings}
            target = _target_from_json(row["candidate_json"])
            candidate = (
                _editable_text(target.tokens)
                if self._workflow_type(job_id) == "mqxliff_translation"
                else _text(target)
            )
            result.append(
                ReviewItem(
                    row["review_item_id"],
                    external_by_internal[row["unit_id"]],
                    source_by_external[external_by_internal[row["unit_id"]]],
                    candidate,
                    findings,
                    not codes or all(code.startswith("TERM-") for code in codes),
                )
            )
        return tuple(result)

    def accept_review(self, review_item_id: str) -> MvpJobStatus:
        item = self._review_row(review_item_id)
        findings = json.loads(item["findings_json"])
        if not findings or not all(value[0].startswith("TERM-") for value in findings):
            raise ValueError("This candidate has structural or numeric findings and must be edited")
        self.store.resolve_review_item(
            review_item_id, _target_from_json(item["candidate_json"]), decision="ACCEPTED"
        )
        return self._finalize_if_ready(item["job_id"])

    def edit_review(self, review_item_id: str, target_text: str) -> MvpJobStatus:
        item = self._review_row(review_item_id)
        unit = self._review_unit(item)
        target_tokens = self._target_from_review_edit(item, target_text)
        findings = production_findings(
            unit.source,
            _text(TargetRevision(target_tokens, "mock")),
            self._terms_for(item["job_id"], unit.source),
        )
        if findings:
            raise ValueError("; ".join(_russian_finding(finding.code) for finding in findings))
        self.store.resolve_review_item(
            review_item_id,
            TargetRevision(target_tokens, "mock", TargetLifecycle.HUMAN_EDITED),
            decision="EDITED",
        )
        return self._finalize_if_ready(item["job_id"])

    def retry_review(self, review_item_id: str) -> MvpJobStatus:
        item = self.store.reopen_review_item_for_retry(review_item_id)
        job = self.store.get_job(item["job_id"])
        unit = self._review_unit(item)
        route = self.router.resolve("bulk_translation")
        execution = _execution(unit.source, job.profile_fingerprint, route.revision)
        checkpoint = next(
            record for record in self.store.units(job.job_id) if record.unit_id == item["unit_id"]
        )
        attempt = self.store.start_attempt(
            checkpoint.unit_id, job.job_id, execution, str(uuid.uuid4())
        )
        candidate_before = _target_from_json(item["candidate_json"])
        if self._workflow_type(job.job_id) == "mqxliff_translation":
            canonical = next(
                value
                for value in self._mq_extraction(job.job_id).units
                if value.external_id == unit.unit_id
            )
            segment = SegmentRequest(
                unit.unit_id,
                canonical.source_tokens,
                candidate_before.tokens,
                candidate_before.tokens,
            )
        else:
            segment = SegmentRequest(
                unit.unit_id, (TextToken(unit.source),), (), (TextToken(unit.source),)
            )
        request = TranslationBatchRequest(
            str(uuid.uuid4()),
            f"mvp-review-{review_item_id}",
            LanguagePair(job.source_language, job.target_language),
            (segment,),
            (),
            route.revision,
            "translation-schema-v1",
            prompt_revision="translation_prompt_v2_terminology",
        )
        response = route.provider.translate(request)
        if len(response.results) != 1 or response.results[0].unit_id != unit.unit_id:
            self.store.reject_attempt(attempt, "INVALID_STRUCTURED_RESPONSE")
            raise ValueError("Provider returned an invalid retry response")
        candidate = TargetRevision(
            response.results[0].target_tokens, "mock", TargetLifecycle.MACHINE_CANDIDATE
        )
        if self._workflow_type(job.job_id) == "mqxliff_translation" and _inline_signature(
            candidate.tokens
        ) != _inline_signature(candidate_before.tokens):
            self.store.reject_attempt(attempt, "INVALID_INLINE_STRUCTURE")
            raise ValueError(
                "Нельзя сохранить перевод: нарушена структура встроенного форматирования."
            )
        value = _text(candidate)
        findings = production_findings(unit.source, value, self._terms_for(job.job_id, unit.source))
        if findings:
            self.store.reject_attempt(attempt, "DETERMINISTIC_QA_FAILURE")
            self.store.refresh_review_item(
                review_item_id,
                candidate,
                execution,
                tuple((finding.code, finding.severity, finding.detail) for finding in findings),
            )
            return self.status(job.job_id)
        self.store.commit_result(checkpoint.unit_id, attempt, execution, candidate)
        self.store.resolve_review_item(review_item_id, candidate, decision="RETRIED")
        return self._finalize_if_ready(job.job_id)

    def _review_row(self, review_item_id: str):
        row = self.store.connection.execute(
            "SELECT * FROM review_items WHERE review_item_id=? AND status='OPEN'", (review_item_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Review item is already resolved or unavailable")
        return row

    def _review_unit(self, row):
        external = next(
            record.adapter_external_id
            for record in self.store.units(row["job_id"])
            if record.unit_id == row["unit_id"]
        )
        if self._workflow_type(row["job_id"]) == "mqxliff_translation":
            found = next(
                unit
                for unit in self._mq_extraction(row["job_id"]).units
                if unit.external_id == external
            )
            return _ReviewUnit(
                external,
                "".join(
                    token.text for token in found.source_tokens if isinstance(token, TextToken)
                ),
            )
        return next(
            unit for unit in self._document(row["job_id"]).units if unit.unit_id == external
        )

    def _target_from_review_edit(
        self, row, target_text: str
    ) -> tuple[TextToken | InlineToken, ...]:
        if self._workflow_type(row["job_id"]) != "mqxliff_translation":
            return (TextToken(target_text),)
        return _tokens_from_editable_text(
            target_text, _target_from_json(row["candidate_json"]).tokens
        )

    def _workflow_type(self, job_id: str) -> str:
        return self.store.connection.execute(
            "SELECT workflow_type FROM jobs WHERE job_id=?", (job_id,)
        ).fetchone()[0]

    def _mq_extraction(self, job_id: str):
        job = self.store.get_job(job_id)
        artifact = self.store.get_artifact(job.source_artifact_id)
        return MQXLIFFAdapter().extract_bytes(
            self.artifacts.read_verified(artifact.content_sha256, artifact.byte_size)
        )

    def _terms_for(self, job_id: str, source: str):
        job = self.store.get_job(job_id)
        service = TerminologyService(
            SQLiteTermRepository(self.store),
            TerminologyContext(
                job.source_language, job.target_language, job.project_id, job.client_id, job.domain
            ),
            (),
        )
        return service.resolve(source).matches

    def _finalize_if_ready(self, job_id: str) -> MvpJobStatus:
        if self.store.review_items(job_id):
            remaining = len(self.store.review_items(job_id))
            self._progress(job_id, "Требуется проверка", 0, remaining, f"осталось: {remaining}")
            return self.status(job_id)
        self.store.transition_job(job_id, "PROCESSING", "all explicit review decisions resolved")
        if self._workflow_type(job_id) == "mqxliff_translation":
            return self._finalize_mqxliff_review(job_id)
        return self.run(job_id)

    def _finalize_mqxliff_review(self, job_id: str) -> MvpJobStatus:
        job = self.store.get_job(job_id)
        extraction = self._mq_extraction(job_id)
        checkpoints = {record.adapter_external_id: record for record in self.store.units(job_id)}
        replacements = []
        for unit in extraction.units:
            result = self.store.latest_result(checkpoints[unit.external_id].unit_id)
            if result is None:
                raise ValueError("MQXLIFF review is incomplete")
            replacements.append(replace(unit, target=result))
        adapter = MQXLIFFAdapter()
        rendered = adapter.render(extraction, tuple(replacements))
        source = self.store.get_artifact(job.source_artifact_id)
        validation = adapter.validate_round_trip(
            self.artifacts.read_verified(source.content_sha256, source.byte_size),
            rendered,
            extraction,
        )
        if not validation.passed:
            raise ValueError(
                "Нельзя сохранить перевод: нарушена структура встроенного форматирования."
            )
        stored = self.artifacts.store_bytes(rendered)
        output = self.store.register_artifact(
            role="deliverable",
            content_sha256=stored.content_sha256,
            byte_size=stored.byte_size,
            storage_path=stored.path,
            original_filename=f"{Path(source.original_filename).stem}_translated.mqxliff",
            detected_format="mqxliff",
            parent_artifact_id=source.artifact_id,
        )
        self.store.transition_job(job_id, "RENDERING", "all MQXLIFF review decisions resolved")
        self.store.link_output_artifact(job_id, output.artifact_id)
        self.store.transition_job(
            job_id, "VALIDATING_OUTPUT", "MQXLIFF round-trip validation passed"
        )
        self.store.mark_units_qa_passed(job_id)
        self.store.complete_job(job_id)
        target = self.workspace.output / output.original_filename
        target.write_bytes(rendered)
        self._progress(job_id, "Готово", len(replacements), len(replacements), target.name)
        return self.status(job_id)

    def _run_mqxliff(self, job_id: str) -> MvpJobStatus:
        workflow = MQXLIFFProviderJobWorkflow(
            self.workspace.data, self.router, BatchPlanner(), BatchPolicy(max_total_attempts=1)
        )
        try:
            self._progress(job_id, "Перевод", 0, len(self.store.units(job_id)))
            try:
                workflow.render_and_validate_batched_job(job_id)
            except RouteExhausted:
                if self.store.get_job(job_id).state == "REVIEW_REQUIRED":
                    self._progress(
                        job_id, "Требуется проверка", 0, len(self.store.review_items(job_id))
                    )
                    return self.status(job_id)
                raise
            job = self.store.get_job(job_id)
            artifact = self.store.get_artifact(job.output_artifact_id)
            name = f"{Path(self.store.get_artifact(job.source_artifact_id).original_filename).stem}_translated.mqxliff"
            target = self.workspace.output / name
            target.write_bytes(
                workflow.artifacts.read_verified(artifact.content_sha256, artifact.byte_size)
            )
            self._progress(
                job_id, "Готово", len(self.store.units(job_id)), len(self.store.units(job_id)), name
            )
            return self.status(job_id)
        finally:
            workflow.store.close()

    def status(self, job_id: str) -> MvpJobStatus:
        row = self.store.connection.execute(
            "SELECT detail FROM job_events WHERE job_id=? AND event_type='mvp_progress' ORDER BY created_at DESC LIMIT 1",
            (job_id,),
        ).fetchone()
        stage, current, total, error = (
            ("Подготовка", 0, 0, None) if row is None else row[0].split("|", 3)
        )
        job = self.store.get_job(job_id)
        output = error if job.output_artifact_id and error else None
        return MvpJobStatus(job_id, job.state, stage, int(current), int(total), output, None)

    def output_path(self, job_id: str) -> Path | None:
        job = self.store.get_job(job_id)
        if not job.output_artifact_id:
            return None
        progress = self.status(job_id)
        if progress.output_filename:
            return self.workspace.output / progress.output_filename
        artifact = self.store.get_artifact(job.output_artifact_id)
        return self.workspace.output / artifact.original_filename

    def _document(self, job_id: str) -> MvpDocument:
        document = self._documents.get(job_id)
        if document is not None:
            return document
        job = self.store.get_job(job_id)
        artifact = self.store.get_artifact(job.source_artifact_id)
        path = Path(artifact.storage_path)
        document = detect_adapter(Path(artifact.original_filename)).extract(path)
        self._documents[job_id] = document
        return document

    def _render(self, job_id: str, document: MvpDocument, targets: dict[str, str]) -> Path:
        job = self.store.get_job(job_id)
        source = self.store.get_artifact(job.source_artifact_id)
        suffix = ".docx" if document.adapter_id == "pdf" else Path(source.original_filename).suffix
        name = f"{Path(source.original_filename).stem}_{job.source_language.upper()}-{job.target_language.upper()}_translated{suffix}"
        destination = self.workspace.output / name
        template = self.store.connection.execute(
            "SELECT a.storage_path FROM job_artifacts j JOIN artifacts a ON a.artifact_id=j.artifact_id WHERE j.job_id=? AND j.role='template'",
            (job_id,),
        ).fetchone()
        if template is not None:
            destination = destination.with_suffix(".docx")
            _render_template(Path(template[0]), targets, destination)
        else:
            detect_adapter(Path(source.original_filename)).render(document, targets, destination)
        stored = self.artifacts.import_file(destination)
        output = self.store.register_artifact(
            role="deliverable",
            content_sha256=stored.content_sha256,
            byte_size=stored.byte_size,
            storage_path=stored.path,
            original_filename=name,
            detected_format=document.adapter_id,
            parent_artifact_id=job.source_artifact_id,
        )
        self.store.link_output_artifact(job_id, output.artifact_id)
        return destination

    def _progress(self, job_id: str, stage: str, current: int, total: int, error: str = "") -> None:
        with self.store.transaction():
            self.store._event(job_id, "mvp_progress", f"{stage}|{current}|{total}|{error[:300]}")


def _canonical(unit, source_language: str, target_language: str, order: int):
    from translink.core.models import SourceLocation, TranslationUnit

    tokens = (TextToken(unit.source),)
    return TranslationUnit(
        unit.unit_id,
        unit.unit_id,
        LanguagePair(source_language, target_language),
        unit.kind,
        order,
        tokens,
        TargetRevision((), "mock", TargetLifecycle.EMPTY),
        SourceLocation("mvp", unit.location),
        token_fingerprint(tokens),
    )


def _execution(source: str, profile: str, route_revision: str) -> str:
    return sha256(
        "\x1f".join((source, profile, route_revision, "translation_prompt_v2_terminology")).encode()
    ).hexdigest()


def _text(target: TargetRevision) -> str:
    return "".join(token.text for token in target.tokens if isinstance(token, TextToken))


def _russian_finding(code: str) -> str:
    descriptions = {
        "TERM-001 REQUIRED_MISSING": "Не использован утверждённый термин.",
        "NUM-001 VALUE_MISSING": "Изменено числовое значение.",
        "DATE-001 VALUE_CHANGED": "Изменена дата.",
        "LIT-001 PROTECTED_LITERAL": "Изменён или потерян защищённый идентификатор.",
    }
    return descriptions.get(code, "Требуется исправление детерминированной проверки.")


def _editable_text(tokens: tuple[TextToken | InlineToken, ...]) -> str:
    values: list[str] = []
    index = 0
    for token in tokens:
        if isinstance(token, TextToken):
            values.append(token.text)
        else:
            index += 1
            values.append(f"[[TL_INLINE:{index}]]")
    return "".join(values)


def _tokens_from_editable_text(
    value: str, candidate: tuple[TextToken | InlineToken, ...]
) -> tuple[TextToken | InlineToken, ...]:
    inline = tuple(token for token in candidate if isinstance(token, InlineToken))
    if not inline:
        return (TextToken(value),)
    import re

    pattern = re.compile(r"\[\[TL_INLINE:(\d+)\]\]")
    markers = [int(match.group(1)) for match in pattern.finditer(value)]
    expected = list(range(1, len(inline) + 1))
    if markers != expected:
        raise ValueError("Нельзя сохранить перевод: нарушена структура встроенного форматирования.")
    parts = pattern.split(value)
    result: list[TextToken | InlineToken] = [TextToken(parts[0])]
    for index in range(1, len(parts), 2):
        result.append(inline[int(parts[index]) - 1])
        result.append(TextToken(parts[index + 1]))
    return tuple(result)


def _inline_signature(
    tokens: tuple[TextToken | InlineToken, ...],
) -> tuple[tuple[str, str | None], ...]:
    return tuple((token.kind, token.pair_id) for token in tokens if isinstance(token, InlineToken))


def _render_template(template: Path, targets: dict[str, str], destination: Path) -> None:
    """Explicit placeholder mode only: ambiguous template mapping must not be guessed."""
    from docx import Document

    document = Document(template)
    values = {"{{content}}": "\n".join(targets.values())}
    values.update({f"{{{{{unit_id}}}}}": target for unit_id, target in targets.items()})
    paragraphs = list(document.paragraphs)
    for table in document.tables:
        paragraphs.extend(
            paragraph for row in table.rows for cell in row.cells for paragraph in cell.paragraphs
        )
    changed = False
    for paragraph in paragraphs:
        for marker, value in values.items():
            if marker in paragraph.text:
                updated = paragraph.text.replace(marker, value)
                for run in paragraph.runs:
                    run.text = ""
                if paragraph.runs:
                    paragraph.runs[0].text = updated
                else:
                    paragraph.add_run(value)
                changed = True
    if not changed:
        raise ValueError("Template mapping is ambiguous: add {{content}} or a unit placeholder")
    document.save(destination)
