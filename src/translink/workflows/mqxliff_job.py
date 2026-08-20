"""Persisted, restart-safe orchestration around the deterministic MQXLIFF adapter."""

from __future__ import annotations

import uuid
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from translink.adapters.mqxliff import MQXLIFFAdapter
from translink.artifacts import ArtifactStore
from translink.core.errors import CheckpointError, InjectedCrash, UnsupportedArtifactError
from translink.core.models import TranslationUnit
from translink.job_glossary import (
    JobGlossaryService,
    JobGlossarySource,
    SourceGlossaryUnit,
)
from translink.persistence import JobRecord, LocalExecutionStore
from translink.translation.mock import MockTranslator


class MQXLIFFJobWorkflow:
    """Coordinates durable local work; translation always occurs outside SQLite transactions."""

    def __init__(self, runtime_root: Path, translator: MockTranslator) -> None:
        self.artifacts = ArtifactStore(runtime_root)
        self.store = LocalExecutionStore(runtime_root)
        self.translator = translator
        self.adapter = MQXLIFFAdapter()
        self.session_id = str(uuid.uuid4())

    def close(self) -> None:
        self.store.close()

    def register_source(self, path: Path) -> str:
        stored = self.artifacts.import_file(path)
        detected = self.adapter.detect(stored.path.read_bytes(), path.name)
        if not detected.supported:
            raise UnsupportedArtifactError("; ".join(detected.reasons))
        artifact = self.store.register_artifact(
            role="source",
            content_sha256=stored.content_sha256,
            byte_size=stored.byte_size,
            storage_path=stored.path,
            original_filename=path.name,
            detected_format=detected.format_name,
        )
        return artifact.artifact_id

    def create_job(
        self,
        source_artifact_id: str,
        *,
        profile_fingerprint: str = "phase3-mock-v1",
        project_id: str | None = None,
        client_id: str | None = None,
        domain: str | None = None,
    ) -> str:
        artifact = self.store.get_artifact(source_artifact_id)
        inspection = self.adapter.inspect_bytes(
            self.artifacts.read_verified(artifact.content_sha256, artifact.byte_size)
        )
        if inspection.language_pair is None:
            raise CheckpointError("source artifact has no language pair")
        return self.store.create_job(
            source_artifact_id,
            inspection.language_pair.source,
            inspection.language_pair.target,
            profile_fingerprint,
            project_id,
            client_id,
            domain,
        ).job_id

    def extract_job(self, job_id: str, supplied_glossary: Path | None = None) -> int:
        job = self.store.get_job(job_id)
        persisted = self.store.units(job_id)
        if persisted:
            summary = JobGlossaryService(self.store, self.artifacts).repository.summary(job_id)
            if not summary.fingerprint or supplied_glossary is not None:
                self._prepare_job_glossary(job_id, self._extract(job), supplied_glossary)
            return len(persisted)
        extraction = self._extract(job)
        self.store.persist_units(
            job_id,
            (
                (unit.external_id, unit.source_fingerprint, unit.source_fingerprint, unit.order)
                for unit in extraction.units
            ),
        )
        self._prepare_job_glossary(job_id, extraction, supplied_glossary)
        self.store.transition_job(job_id, "EXTRACTED", "MQXLIFF units checkpointed")
        return len(extraction.units)

    def _prepare_job_glossary(
        self, job_id: str, extraction, supplied_glossary: Path | None
    ) -> None:
        job = self.store.get_job(job_id)
        artifact = self.store.get_artifact(job.source_artifact_id)
        JobGlossaryService(self.store, self.artifacts).prepare(
            job_id,
            (
                JobGlossarySource(
                    artifact.artifact_id,
                    artifact.original_filename,
                    tuple(
                        SourceGlossaryUnit(
                            unit.external_id,
                            "".join(
                                token.text for token in unit.source_tokens if hasattr(token, "text")
                            ),
                        )
                        for unit in extraction.units
                    ),
                ),
            ),
            supplied_glossary,
        )

    def process_job(
        self,
        job_id: str,
        *,
        crash_before_commit_at: int | None = None,
        crash_after_durable_results: int | None = None,
    ) -> int:
        """Persist each mock result atomically; crash hooks model process termination boundaries."""

        job = self.store.get_job(job_id)
        if job.state == "COMPLETED":
            return 0
        if not self.store.units(job_id):
            self.extract_job(job_id)
        self.store.recover_stale_work(job_id)
        if self.store.get_job(job_id).state == "EXTRACTED":
            self.store.transition_job(job_id, "PROCESSING", "processing started")
        job = self.store.get_job(job_id)
        extraction = self._extract(job)
        persisted = {unit.adapter_external_id: unit for unit in self.store.units(job_id)}
        processed = durable_this_call = 0
        for unit in extraction.units:
            checkpoint = persisted[unit.external_id]
            fingerprint = execution_fingerprint(unit, job.profile_fingerprint, self.translator.mode)
            if self.store.reusable_result(checkpoint.unit_id, fingerprint) is not None:
                continue
            attempt_id = self.store.start_attempt(
                checkpoint.unit_id, job_id, fingerprint, self.session_id
            )
            translated = self.translator.translate_unit(unit)
            processed += 1
            if crash_before_commit_at is not None and processed == crash_before_commit_at:
                raise InjectedCrash("injected crash before result commit")
            self.store.commit_result(checkpoint.unit_id, attempt_id, fingerprint, translated.target)
            durable_this_call += 1
            if (
                crash_after_durable_results is not None
                and durable_this_call == crash_after_durable_results
            ):
                raise InjectedCrash("injected crash after durable result commit")
        return processed

    def render_and_validate_job(
        self,
        job_id: str,
        *,
        fail_after_temp_write: bool = False,
        crash_after_output_registration: bool = False,
    ) -> JobRecord:
        job = self.store.get_job(job_id)
        if job.state == "COMPLETED":
            return job
        self.process_job(job_id)
        job = self.store.get_job(job_id)
        if job.state == "PROCESSING":
            self.store.transition_job(job_id, "RENDERING", "all unit results durable")
        output = self._existing_or_render(job_id, fail_after_temp_write)
        if crash_after_output_registration:
            raise InjectedCrash("injected crash after output registration")
        source = self._source_bytes(job)
        validation = self.adapter.validate_round_trip(source, output, self._extract(job))
        if not validation.passed:
            raise CheckpointError(
                "rendered artifact did not pass round-trip validation: "
                + ", ".join(finding.code for finding in validation.findings)
            )
        self.store.mark_units_qa_passed(job_id)
        self.store.complete_job(job_id)
        return self.store.get_job(job_id)

    def _existing_or_render(self, job_id: str, fail_after_temp_write: bool) -> bytes:
        job = self.store.get_job(job_id)
        if job.output_artifact_id is not None:
            artifact = self.store.get_artifact(job.output_artifact_id)
            if self.artifacts.exists_verified(artifact.content_sha256, artifact.byte_size):
                return self.artifacts.read_verified(artifact.content_sha256, artifact.byte_size)
        extraction = self._extract(job)
        rendered = self.adapter.render(
            extraction, self._units_with_durable_results(job, extraction.units)
        )
        stored = self.artifacts.store_bytes(rendered, fail_after_temp_write=fail_after_temp_write)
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

    def _units_with_durable_results(
        self, job: JobRecord, extracted: tuple[TranslationUnit, ...]
    ) -> tuple[TranslationUnit, ...]:
        checkpoints = {unit.adapter_external_id: unit for unit in self.store.units(job.job_id)}
        replacements: list[TranslationUnit] = []
        for unit in extracted:
            checkpoint = checkpoints[unit.external_id]
            fingerprint = execution_fingerprint(unit, job.profile_fingerprint, self.translator.mode)
            target = self.store.reusable_result(checkpoint.unit_id, fingerprint)
            if target is None:
                raise CheckpointError(f"unit {unit.external_id} has no durable result")
            replacements.append(replace(unit, target=target))
        return tuple(replacements)

    def _extract(self, job: JobRecord):
        return self.adapter.extract_bytes(self._source_bytes(job))

    def _source_bytes(self, job: JobRecord) -> bytes:
        artifact = self.store.get_artifact(job.source_artifact_id)
        return self.artifacts.read_verified(artifact.content_sha256, artifact.byte_size)


def execution_fingerprint(
    unit: TranslationUnit, profile_fingerprint: str, route_fingerprint: str
) -> str:
    """A result is reusable only under the complete local execution configuration."""

    material = "\x1f".join(
        (
            unit.source_fingerprint,
            unit.language_pair.source,
            unit.language_pair.target,
            profile_fingerprint,
            route_fingerprint,
            "prompt-schema:none-phase3",
        )
    )
    return sha256(material.encode("utf-8")).hexdigest()
