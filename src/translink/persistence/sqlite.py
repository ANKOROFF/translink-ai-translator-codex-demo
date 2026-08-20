"""Explicit SQLite repositories for local jobs, checkpoints and audit history."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from translink.core.errors import DatabaseError, InvalidStateTransition, JobNotFound
from translink.core.models import TargetLifecycle, TargetRevision, TextToken, Token
from translink.persistence.schema import (
    DDL,
    SCHEMA_VERSION,
    V2_DDL,
    V3_DDL,
    V4_DDL,
    V5_DDL,
    V6_DDL,
    V7_DDL,
    V8_DDL,
)

JobState = Literal[
    "CREATED",
    "EXTRACTED",
    "PROCESSING",
    "REVIEW_REQUIRED",
    "RENDERING",
    "VALIDATING_OUTPUT",
    "COMPLETED",
    "FAILED",
]
UnitState = Literal["PENDING", "IN_PROGRESS", "RESULT_DURABLE", "QA_PASSED", "QA_FAILED"]

_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"EXTRACTED", "FAILED"}),
    "EXTRACTED": frozenset({"PROCESSING", "FAILED"}),
    "PROCESSING": frozenset({"PROCESSING", "REVIEW_REQUIRED", "RENDERING", "FAILED"}),
    "REVIEW_REQUIRED": frozenset({"PROCESSING", "FAILED"}),
    "RENDERING": frozenset({"RENDERING", "VALIDATING_OUTPUT", "FAILED"}),
    "VALIDATING_OUTPUT": frozenset({"COMPLETED", "RENDERING", "FAILED"}),
    "COMPLETED": frozenset(),
    "FAILED": frozenset(),
}


@dataclass(frozen=True, slots=True)
class JobRecord:
    job_id: str
    state: JobState
    source_artifact_id: str
    output_artifact_id: str | None
    source_language: str
    target_language: str
    profile_fingerprint: str
    project_id: str | None = None
    client_id: str | None = None
    domain: str | None = None


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    artifact_id: str
    content_sha256: str
    byte_size: int
    storage_path: str
    original_filename: str


@dataclass(frozen=True, slots=True)
class UnitRecord:
    unit_id: str
    adapter_external_id: str
    source_fingerprint: str
    order_index: int
    state: UnitState
    active_result_id: str | None


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def new_id() -> str:
    return str(uuid.uuid4())


class LocalExecutionStore:
    """Small transactional persistence boundary; no transaction spans external work."""

    def __init__(self, runtime_root: Path) -> None:
        runtime_root.mkdir(parents=True, exist_ok=True)
        self.path = runtime_root / "translink.sqlite3"
        try:
            self.connection = sqlite3.connect(self.path, isolation_level=None)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            self.connection.execute("PRAGMA busy_timeout = 5000")
            self.connection.execute("PRAGMA journal_mode = WAL")
            self._initialize_schema()
        except sqlite3.DatabaseError as exc:
            raise DatabaseError(f"cannot open local execution database: {exc}") from exc

    def close(self) -> None:
        self.connection.close()

    def _initialize_schema(self) -> None:
        row = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_info'"
        ).fetchone()
        if row is None:
            self.connection.executescript(DDL)
            self.connection.execute(
                "INSERT INTO schema_info(version) VALUES (?)", (SCHEMA_VERSION,)
            )
            return
        version = self.connection.execute("SELECT version FROM schema_info").fetchone()[0]
        if version == 1:
            self.connection.executescript(V2_DDL)
            version = 2
        if version == 2:
            self.connection.executescript(V3_DDL)
            version = 3
        if version == 3:
            self.connection.executescript(V4_DDL)
            version = 4
        if version == 4:
            self.connection.executescript(V5_DDL)
            version = 5
        if version == 5:
            self.connection.executescript(V6_DDL)
            version = 6
        if version == 6:
            self.connection.executescript(V7_DDL)
            version = 7
        if version == 7:
            self.connection.executescript(V8_DDL)
            self.connection.execute("UPDATE schema_info SET version = ?", (SCHEMA_VERSION,))
        elif version != SCHEMA_VERSION:
            raise DatabaseError(
                f"unsupported local database schema {version}; expected {SCHEMA_VERSION}"
            )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        try:
            self.connection.execute("BEGIN IMMEDIATE")
            yield
            self.connection.execute("COMMIT")
        except sqlite3.DatabaseError as exc:
            try:
                self.connection.execute("ROLLBACK")
            except sqlite3.DatabaseError:
                pass
            raise DatabaseError(str(exc)) from exc
        except BaseException:
            try:
                self.connection.execute("ROLLBACK")
            except sqlite3.DatabaseError:
                pass
            raise

    def schema_version(self) -> int:
        return int(self.connection.execute("SELECT version FROM schema_info").fetchone()[0])

    def register_artifact(
        self,
        *,
        role: str,
        content_sha256: str,
        byte_size: int,
        storage_path: Path,
        original_filename: str,
        detected_format: str | None = None,
        parent_artifact_id: str | None = None,
    ) -> ArtifactRecord:
        existing = self.connection.execute(
            "SELECT * FROM artifacts WHERE content_sha256 = ?", (content_sha256,)
        ).fetchone()
        if existing is not None:
            return _artifact_from_row(existing)
        artifact = ArtifactRecord(
            new_id(), content_sha256, byte_size, str(storage_path), original_filename
        )
        with self.transaction():
            self.connection.execute(
                """INSERT INTO artifacts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    artifact.artifact_id,
                    role,
                    content_sha256,
                    byte_size,
                    detected_format,
                    artifact.storage_path,
                    original_filename,
                    parent_artifact_id,
                    utc_now(),
                ),
            )
        return artifact

    def get_artifact(self, artifact_id: str) -> ArtifactRecord:
        row = self.connection.execute(
            "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)
        ).fetchone()
        if row is None:
            raise DatabaseError(f"artifact {artifact_id} not found")
        return _artifact_from_row(row)

    def create_job(
        self,
        source_artifact_id: str,
        source_language: str,
        target_language: str,
        profile_fingerprint: str,
        project_id: str | None = None,
        client_id: str | None = None,
        domain: str | None = None,
        workflow_type: str = "mqxliff_translation",
    ) -> JobRecord:
        job = JobRecord(
            new_id(),
            "CREATED",
            source_artifact_id,
            None,
            source_language,
            target_language,
            profile_fingerprint,
            project_id,
            client_id,
            domain,
        )
        now = utc_now()
        with self.transaction():
            self.connection.execute(
                """INSERT INTO jobs(job_id, workflow_type, state, source_language, target_language,
                   profile_fingerprint, source_artifact_id, correlation_id, created_at, updated_at,
                   project_id, client_id, domain)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job.job_id,
                    workflow_type,
                    job.state,
                    source_language,
                    target_language,
                    profile_fingerprint,
                    source_artifact_id,
                    new_id(),
                    now,
                    now,
                    project_id,
                    client_id,
                    domain,
                ),
            )
            self.connection.execute(
                """INSERT INTO job_glossaries(
                   job_id, revision, fingerprint, mandatory_fingerprint, artifact_id,
                   prepared_at, created_at, updated_at)
                   VALUES (?, 0, '', '', NULL, NULL, ?, ?)""",
                (job.job_id, now, now),
            )
            self._event(job.job_id, "job_created", "source registered")
        return job

    def get_job(self, job_id: str) -> JobRecord:
        row = self.connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobNotFound(job_id)
        return JobRecord(
            row["job_id"],
            row["state"],
            row["source_artifact_id"],
            row["output_artifact_id"],
            row["source_language"],
            row["target_language"],
            row["profile_fingerprint"],
            row["project_id"],
            row["client_id"],
            row["domain"],
        )

    def transition_job(self, job_id: str, target: JobState, detail: str) -> None:
        job = self.get_job(job_id)
        if job.state == target:
            return
        if target not in _TRANSITIONS[job.state]:
            raise InvalidStateTransition(f"job {job_id}: {job.state} -> {target} is not allowed")
        now = utc_now()
        with self.transaction():
            self.connection.execute(
                "UPDATE jobs SET state=?, updated_at=?, started_at=COALESCE(started_at, ?) WHERE job_id=?",
                (target, now, now, job_id),
            )
            self._event(job_id, "job_state", f"{job.state}->{target}: {detail}")

    def persist_units(self, job_id: str, units: Iterable[tuple[str, str, str, int]]) -> None:
        now = utc_now()
        values = [(new_id(), job_id, *unit, "PENDING", None, None, now) for unit in units]
        with self.transaction():
            self.connection.executemany(
                """INSERT OR IGNORE INTO units(unit_id, job_id, adapter_external_id, unit_fingerprint,
                   source_fingerprint, order_index, state, active_result_id, execution_owner, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                values,
            )
            self._event(job_id, "units_extracted", str(len(values)))

    def units(self, job_id: str) -> tuple[UnitRecord, ...]:
        rows = self.connection.execute(
            "SELECT * FROM units WHERE job_id=? ORDER BY order_index", (job_id,)
        ).fetchall()
        return tuple(_unit_from_row(row) for row in rows)

    def recover_stale_work(self, job_id: str) -> int:
        now = utc_now()
        with self.transaction():
            cursor = self.connection.execute(
                "UPDATE units SET state='PENDING', execution_owner=NULL, updated_at=? "
                "WHERE job_id=? AND state='IN_PROGRESS'",
                (now, job_id),
            )
            self.connection.execute(
                "UPDATE attempts SET state='UNKNOWN', finished_at=?, error_code='PROCESS_INTERRUPTED' "
                "WHERE job_id=? AND state='IN_FLIGHT'",
                (now, job_id),
            )
            if cursor.rowcount:
                self._event(job_id, "stale_work_recovered", str(cursor.rowcount))
            return cursor.rowcount

    def reusable_result(self, unit_id: str, execution_fingerprint: str) -> TargetRevision | None:
        row = self.connection.execute(
            "SELECT target_json FROM results WHERE unit_id=? AND execution_fingerprint=? AND result_state='DURABLE'",
            (unit_id, execution_fingerprint),
        ).fetchone()
        return _target_from_json(row[0]) if row is not None else None

    def latest_result(self, unit_id: str) -> TargetRevision | None:
        row = self.connection.execute(
            "SELECT target_json FROM results WHERE unit_id=? ORDER BY created_at DESC LIMIT 1",
            (unit_id,),
        ).fetchone()
        return _target_from_json(row[0]) if row is not None else None

    def start_attempt(
        self, unit_id: str, job_id: str, execution_fingerprint: str, session_id: str
    ) -> str:
        now = utc_now()
        with self.transaction():
            current = self.connection.execute(
                "SELECT state FROM units WHERE unit_id=?", (unit_id,)
            ).fetchone()
            if current is None:
                raise DatabaseError(f"unit {unit_id} not found")
            if current[0] == "RESULT_DURABLE":
                raise InvalidStateTransition(f"unit {unit_id} already has durable result")
            attempt_no = self.connection.execute(
                "SELECT COALESCE(MAX(attempt_number), 0) + 1 FROM attempts WHERE unit_id=?",
                (unit_id,),
            ).fetchone()[0]
            attempt_id = new_id()
            self.connection.execute(
                "UPDATE units SET state='IN_PROGRESS', execution_owner=?, updated_at=? WHERE unit_id=?",
                (session_id, now, unit_id),
            )
            self.connection.execute(
                """INSERT INTO attempts VALUES (?, ?, ?, ?, ?, 'IN_FLIGHT', ?, ?, NULL, NULL, NULL)""",
                (attempt_id, job_id, unit_id, attempt_no, execution_fingerprint, session_id, now),
            )
        return attempt_id

    def commit_result(
        self, unit_id: str, attempt_id: str, execution_fingerprint: str, target: TargetRevision
    ) -> None:
        now = utc_now()
        with self.transaction():
            existing = self.connection.execute(
                "SELECT result_id FROM results WHERE unit_id=? AND execution_fingerprint=?",
                (unit_id, execution_fingerprint),
            ).fetchone()
            result_id = existing[0] if existing is not None else new_id()
            if existing is None:
                self.connection.execute(
                    "INSERT INTO results VALUES (?, ?, ?, ?, 'DURABLE', ?, ?)",
                    (
                        result_id,
                        unit_id,
                        execution_fingerprint,
                        _target_to_json(target),
                        target.origin,
                        now,
                    ),
                )
            self.connection.execute(
                """UPDATE units SET state='RESULT_DURABLE', active_result_id=?, execution_owner=NULL,
                   updated_at=? WHERE unit_id=?""",
                (result_id, now, unit_id),
            )
            self.connection.execute(
                "UPDATE attempts SET state='COMMITTED', finished_at=? WHERE attempt_id=?",
                (now, attempt_id),
            )

    def reject_attempt(self, attempt_id: str, code: str) -> None:
        with self.transaction():
            self.connection.execute(
                "UPDATE attempts SET state='QA_REJECTED', finished_at=?, error_code=? WHERE attempt_id=?",
                (utc_now(), code, attempt_id),
            )

    def link_output_artifact(self, job_id: str, artifact_id: str) -> None:
        now = utc_now()
        with self.transaction():
            self.connection.execute(
                "INSERT OR REPLACE INTO job_artifacts(job_id, role, artifact_id, created_at) VALUES (?, 'rendered', ?, ?)",
                (job_id, artifact_id, now),
            )
            self.connection.execute(
                "UPDATE jobs SET output_artifact_id=?, updated_at=? WHERE job_id=?",
                (artifact_id, now, job_id),
            )
            self._event(job_id, "output_registered", artifact_id)

    def link_job_artifact(self, job_id: str, role: str, artifact_id: str) -> None:
        now = utc_now()
        with self.transaction():
            self.connection.execute(
                """INSERT INTO job_artifacts(job_id, role, artifact_id, created_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(job_id, role) DO UPDATE SET
                     artifact_id=excluded.artifact_id, created_at=excluded.created_at""",
                (job_id, role, artifact_id, now),
            )
            self._event(job_id, "job_artifact_registered", f"{role}:{artifact_id}")

    def mark_units_qa_passed(self, job_id: str) -> None:
        with self.transaction():
            self.connection.execute(
                "UPDATE units SET state='QA_PASSED', updated_at=? "
                "WHERE job_id=? AND state='RESULT_DURABLE'",
                (utc_now(), job_id),
            )
            self._event(job_id, "unit_qa_passed", "round-trip validation passed")

    def complete_job(self, job_id: str) -> None:
        self.transition_job(job_id, "VALIDATING_OUTPUT", "round-trip validation started")
        now = utc_now()
        with self.transaction():
            self.connection.execute(
                "UPDATE jobs SET state='COMPLETED', completed_at=?, updated_at=? WHERE job_id=?",
                (now, now, job_id),
            )
            self._event(job_id, "job_completed", "round-trip validation passed")

    def attempts(self, job_id: str) -> tuple[sqlite3.Row, ...]:
        return tuple(
            self.connection.execute(
                "SELECT * FROM attempts WHERE job_id=? ORDER BY started_at", (job_id,)
            )
        )

    def persist_batches(
        self,
        job_id: str,
        batches: Iterable[
            tuple[int, str, str, str, str, tuple[str, ...], str, tuple[str, ...], str]
        ],
    ) -> tuple[sqlite3.Row, ...]:
        """Persist deterministic planning once; later resumes reuse this exact membership."""
        by_external = {unit.adapter_external_id: unit.unit_id for unit in self.units(job_id)}
        with self.transaction():
            for (
                ordinal,
                fingerprint,
                execution,
                route_id,
                route_revision,
                external_ids,
                terminology_fingerprint,
                effective_term_ids,
                prompt_revision,
            ) in batches:
                existing = self.connection.execute(
                    "SELECT * FROM batches WHERE job_id=? AND ordinal=?", (job_id, ordinal)
                ).fetchone()
                if existing is not None:
                    if existing["batch_fingerprint"] != fingerprint:
                        raise InvalidStateTransition("batch plan changed for existing job")
                    if existing["execution_fingerprint"] != execution:
                        raise InvalidStateTransition(
                            "effective execution inputs changed for existing batch plan"
                        )
                    continue
                batch_id = new_id()
                now = utc_now()
                self.connection.execute(
                    """INSERT INTO batches(
                       batch_id, job_id, ordinal, batch_fingerprint, execution_fingerprint,
                       route_id, route_revision, state, terminology_fingerprint,
                       effective_term_ids_json, prompt_revision, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?, ?)""",
                    (
                        batch_id,
                        job_id,
                        ordinal,
                        fingerprint,
                        execution,
                        route_id,
                        route_revision,
                        terminology_fingerprint,
                        json.dumps(effective_term_ids, separators=(",", ":")),
                        prompt_revision,
                        now,
                        now,
                    ),
                )
                self.connection.executemany(
                    "INSERT INTO batch_units VALUES (?, ?, ?)",
                    [
                        (batch_id, by_external[external_id], index)
                        for index, external_id in enumerate(external_ids)
                    ],
                )
            self._event(job_id, "batches_planned", "persisted deterministic batches")
        return self.batches(job_id)

    def batches(self, job_id: str) -> tuple[sqlite3.Row, ...]:
        return tuple(
            self.connection.execute(
                "SELECT * FROM batches WHERE job_id=? ORDER BY ordinal", (job_id,)
            )
        )

    def batch_unit_ids(self, batch_id: str) -> tuple[str, ...]:
        return tuple(
            row[0]
            for row in self.connection.execute(
                "SELECT unit_id FROM batch_units WHERE batch_id=? ORDER BY ordinal", (batch_id,)
            )
        )

    def start_batch_attempt(
        self, batch_id: str, session_id: str, route_id: str, route_revision: str
    ) -> str:
        with self.transaction():
            attempt_number = self.connection.execute(
                "SELECT COALESCE(MAX(attempt_number), 0) + 1 FROM batch_attempts WHERE batch_id=?",
                (batch_id,),
            ).fetchone()[0]
            attempt_id = new_id()
            now = utc_now()
            self.connection.execute(
                "UPDATE batches SET state='IN_PROGRESS', updated_at=? WHERE batch_id=?",
                (now, batch_id),
            )
            self.connection.execute(
                "INSERT INTO batch_attempts VALUES (?, ?, ?, ?, ?, 'IN_FLIGHT', ?, ?, NULL, NULL, NULL)",
                (attempt_id, batch_id, attempt_number, route_id, route_revision, session_id, now),
            )
        return attempt_id

    def fail_batch_attempt(
        self, batch_id: str, attempt_id: str, code: str, detail: str, retryable: bool
    ) -> None:
        now = utc_now()
        with self.transaction():
            self.connection.execute(
                "UPDATE batch_attempts SET state=?, finished_at=?, error_code=?, error_detail_redacted=? WHERE batch_attempt_id=?",
                ("FAILED", now, code, detail[:500], attempt_id),
            )
            self.connection.execute(
                "UPDATE batches SET state=?, updated_at=? WHERE batch_id=?",
                ("RETRYABLE" if retryable else "REVIEW_REQUIRED", now, batch_id),
            )

    def commit_batch_results(
        self,
        batch_id: str,
        attempt_id: str,
        results: Iterable[tuple[str, str, TargetRevision]],
        usage: tuple[
            str, str, int, int, int, int, int | None, int | None, float, float | None, str, str
        ],
    ) -> None:
        """Atomically persist every unit target, usage and the durable batch checkpoint."""
        now = utc_now()
        with self.transaction():
            for unit_id, execution_fingerprint, target in results:
                existing = self.connection.execute(
                    "SELECT result_id FROM results WHERE unit_id=? AND execution_fingerprint=?",
                    (unit_id, execution_fingerprint),
                ).fetchone()
                result_id = existing[0] if existing else new_id()
                if existing is None:
                    self.connection.execute(
                        "INSERT INTO results VALUES (?, ?, ?, ?, 'DURABLE', ?, ?)",
                        (
                            result_id,
                            unit_id,
                            execution_fingerprint,
                            _target_to_json(target),
                            target.origin,
                            now,
                        ),
                    )
                self.connection.execute(
                    "UPDATE units SET state='RESULT_DURABLE', active_result_id=?, execution_owner=NULL, updated_at=? WHERE unit_id=?",
                    (result_id, now, unit_id),
                )
            self.connection.execute(
                "UPDATE batch_attempts SET state='COMMITTED', finished_at=? WHERE batch_attempt_id=?",
                (now, attempt_id),
            )
            self.connection.execute(
                "UPDATE batches SET state='RESULT_DURABLE', updated_at=? WHERE batch_id=?",
                (now, batch_id),
            )
            self.connection.execute(
                "INSERT INTO usage_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id(), attempt_id, *usage, now),
            )

    def commit_pass_through_results(
        self,
        job_id: str,
        results: Iterable[tuple[str, str, TargetRevision]],
    ) -> int:
        """Persist deterministic non-provider results without fake attempts or usage."""
        now = utc_now()
        committed = 0
        with self.transaction():
            for unit_id, execution_fingerprint, target in results:
                existing = self.connection.execute(
                    "SELECT result_id FROM results WHERE unit_id=? AND execution_fingerprint=?",
                    (unit_id, execution_fingerprint),
                ).fetchone()
                result_id = existing[0] if existing else new_id()
                if existing is None:
                    self.connection.execute(
                        "INSERT INTO results VALUES (?, ?, ?, ?, 'DURABLE', ?, ?)",
                        (
                            result_id,
                            unit_id,
                            execution_fingerprint,
                            _target_to_json(target),
                            target.origin,
                            now,
                        ),
                    )
                    committed += 1
                self.connection.execute(
                    """UPDATE units SET state='RESULT_DURABLE', active_result_id=?,
                       execution_owner=NULL, updated_at=? WHERE unit_id=?""",
                    (result_id, now, unit_id),
                )
            if committed:
                self._event(job_id, "pass_through_results", str(committed))
        return committed

    def reject_batch_candidate(
        self,
        batch_id: str,
        attempt_id: str,
        findings: Iterable[tuple[str | None, str, str, str]],
        usage: tuple[
            str, str, int, int, int, int, int | None, int | None, float, float | None, str, str
        ],
        *,
        retryable: bool,
    ) -> None:
        """Audit a structurally valid provider response rejected by deterministic QA."""
        now = utc_now()
        with self.transaction():
            job_id = self.connection.execute(
                "SELECT job_id FROM batches WHERE batch_id=?", (batch_id,)
            ).fetchone()[0]
            rows = tuple(findings)
            self.connection.execute(
                """UPDATE batch_attempts SET state='QA_REJECTED', finished_at=?,
                   error_code='DETERMINISTIC_QA_FAILURE', error_detail_redacted=?
                   WHERE batch_attempt_id=?""",
                (now, ",".join(sorted({row[1] for row in rows}))[:500], attempt_id),
            )
            self.connection.execute(
                "UPDATE batches SET state=?, updated_at=? WHERE batch_id=?",
                ("RETRYABLE" if retryable else "REVIEW_REQUIRED", now, batch_id),
            )
            self.connection.execute(
                "INSERT INTO usage_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id(), attempt_id, *usage, now),
            )
            self.connection.executemany(
                "INSERT INTO qa_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (new_id(), job_id, batch_id, unit_id, code, severity, detail[:500], now)
                    for unit_id, code, severity, detail in rows
                ],
            )
            self._event(job_id, "qa_candidate_rejected", ",".join(sorted({r[1] for r in rows})))

    def mark_job_review_required(self, job_id: str, detail: str) -> None:
        self.transition_job(job_id, "REVIEW_REQUIRED", detail)

    def qa_findings(self, job_id: str) -> tuple[sqlite3.Row, ...]:
        return tuple(
            self.connection.execute(
                "SELECT * FROM qa_findings WHERE job_id=? ORDER BY created_at, finding_id",
                (job_id,),
            )
        )

    def create_review_item(
        self,
        job_id: str,
        unit_id: str,
        candidate: TargetRevision,
        execution_fingerprint: str,
        findings: Iterable[tuple[str, str, str]],
    ) -> str:
        """Durably retain a rejected candidate for an explicit human decision."""
        review_item_id, now = new_id(), utc_now()
        payload = json.dumps(tuple(findings), ensure_ascii=False, separators=(",", ":"))
        with self.transaction():
            self.connection.execute(
                """INSERT INTO review_items VALUES (?, ?, ?, ?, ?, ?, 'OPEN', NULL, NULL, NULL, ?, ?)""",
                (
                    review_item_id,
                    job_id,
                    unit_id,
                    _target_to_json(candidate),
                    execution_fingerprint,
                    payload,
                    now,
                    now,
                ),
            )
            self._event(job_id, "review_item_created", review_item_id)
        return review_item_id

    def review_items(self, job_id: str, *, open_only: bool = True) -> tuple[sqlite3.Row, ...]:
        sql = "SELECT * FROM review_items WHERE job_id=?"
        if open_only:
            sql += " AND status='OPEN'"
        sql += " ORDER BY created_at, review_item_id"
        return tuple(self.connection.execute(sql, (job_id,)))

    def resolve_review_item(
        self,
        review_item_id: str,
        target: TargetRevision,
        *,
        decision: str,
        actor: str = "USER",
    ) -> None:
        row = self.connection.execute(
            "SELECT * FROM review_items WHERE review_item_id=?", (review_item_id,)
        ).fetchone()
        if row is None or row["status"] != "OPEN":
            raise DatabaseError("review item is unavailable or already resolved")
        now = utc_now()
        with self.transaction():
            existing = self.connection.execute(
                "SELECT result_id FROM results WHERE unit_id=? AND execution_fingerprint=?",
                (row["unit_id"], row["execution_fingerprint"]),
            ).fetchone()
            result_id = existing[0] if existing else new_id()
            if existing is None:
                self.connection.execute(
                    "INSERT INTO results VALUES (?, ?, ?, ?, 'DURABLE', ?, ?)",
                    (
                        result_id,
                        row["unit_id"],
                        row["execution_fingerprint"],
                        _target_to_json(target),
                        target.origin,
                        now,
                    ),
                )
            self.connection.execute(
                "UPDATE units SET state='RESULT_DURABLE', active_result_id=?, updated_at=? WHERE unit_id=?",
                (result_id, now, row["unit_id"]),
            )
            self.connection.execute(
                """UPDATE review_items SET status='RESOLVED', decision=?, actor=?, decided_at=?,
                   updated_at=? WHERE review_item_id=?""",
                (decision, actor, now, now, review_item_id),
            )
            self._event(row["job_id"], "review_item_resolved", f"{review_item_id}:{decision}")

    def reopen_review_item_for_retry(self, review_item_id: str) -> sqlite3.Row:
        row = self.connection.execute(
            "SELECT * FROM review_items WHERE review_item_id=?", (review_item_id,)
        ).fetchone()
        if row is None or row["status"] != "OPEN":
            raise DatabaseError("review item is unavailable or already resolved")
        with self.transaction():
            self._event(row["job_id"], "review_item_retried", review_item_id)
        return row

    def refresh_review_item(
        self,
        review_item_id: str,
        candidate: TargetRevision,
        execution_fingerprint: str,
        findings: Iterable[tuple[str, str, str]],
    ) -> None:
        payload = json.dumps(tuple(findings), ensure_ascii=False, separators=(",", ":"))
        with self.transaction():
            self.connection.execute(
                """UPDATE review_items SET candidate_json=?, execution_fingerprint=?, findings_json=?,
                   updated_at=? WHERE review_item_id=? AND status='OPEN'""",
                (
                    _target_to_json(candidate),
                    execution_fingerprint,
                    payload,
                    utc_now(),
                    review_item_id,
                ),
            )

    def recover_stale_batches(self, job_id: str) -> int:
        now = utc_now()
        with self.transaction():
            cursor = self.connection.execute(
                "UPDATE batches SET state='RETRYABLE', updated_at=? WHERE job_id=? AND state='IN_PROGRESS'",
                (now, job_id),
            )
            self.connection.execute(
                "UPDATE batch_attempts SET state='UNKNOWN', finished_at=?, error_code='PROCESS_INTERRUPTED' "
                "WHERE batch_id IN (SELECT batch_id FROM batches WHERE job_id=?) AND state='IN_FLIGHT'",
                (now, job_id),
            )
            return cursor.rowcount

    def batch_attempts(self, job_id: str) -> tuple[sqlite3.Row, ...]:
        return tuple(
            self.connection.execute(
                "SELECT a.* FROM batch_attempts a JOIN batches b ON b.batch_id=a.batch_id WHERE b.job_id=? ORDER BY a.started_at",
                (job_id,),
            )
        )

    def usage(self, job_id: str) -> tuple[sqlite3.Row, ...]:
        return tuple(
            self.connection.execute(
                "SELECT u.* FROM usage_records u JOIN batch_attempts a ON a.batch_attempt_id=u.batch_attempt_id "
                "JOIN batches b ON b.batch_id=a.batch_id WHERE b.job_id=? ORDER BY u.created_at",
                (job_id,),
            )
        )

    def _event(self, job_id: str, event_type: str, detail: str) -> None:
        self.connection.execute(
            "INSERT INTO job_events VALUES (?, ?, ?, ?, ?)",
            (new_id(), job_id, event_type, detail, utc_now()),
        )


def _artifact_from_row(row: sqlite3.Row) -> ArtifactRecord:
    return ArtifactRecord(
        row["artifact_id"],
        row["content_sha256"],
        row["byte_size"],
        row["storage_path"],
        row["original_filename"],
    )


def _unit_from_row(row: sqlite3.Row) -> UnitRecord:
    return UnitRecord(
        row["unit_id"],
        row["adapter_external_id"],
        row["source_fingerprint"],
        row["order_index"],
        row["state"],
        row["active_result_id"],
    )


def _target_to_json(target: TargetRevision) -> str:
    tokens = [
        {"type": "text", "text": token.text}
        if isinstance(token, TextToken)
        else {
            "type": "inline",
            "occurrence_id": token.occurrence_id,
            "kind": token.kind,
            "pair_id": token.pair_id,
        }
        for token in target.tokens
    ]
    return json.dumps(
        {"tokens": tokens, "origin": target.origin, "lifecycle": target.lifecycle.value},
        separators=(",", ":"),
    )


def _target_from_json(payload: str) -> TargetRevision:
    from translink.core.models import InlineToken

    parsed = json.loads(payload)
    tokens: list[Token] = []
    for item in parsed["tokens"]:
        if item["type"] == "text":
            tokens.append(TextToken(item["text"]))
        else:
            tokens.append(InlineToken(item["occurrence_id"], item["kind"], item["pair_id"]))
    return TargetRevision(tuple(tokens), parsed["origin"], TargetLifecycle(parsed["lifecycle"]))
