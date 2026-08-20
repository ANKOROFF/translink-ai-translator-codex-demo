"""Durable per-job glossary workspace: approved knowledge plus reviewable candidates."""

from __future__ import annotations

import json
import os
import re
import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Protocol

from openpyxl import Workbook, load_workbook

from translink.artifacts import ArtifactStore
from translink.core.errors import TerminologyConflictError
from translink.persistence import LocalExecutionStore
from translink.terminology import (
    SQLiteTermRepository,
    TermEntry,
    TerminologyContext,
    TermScope,
    TermStatus,
    import_xlsx,
    normalize_for_match,
)
from translink.translation.production_qa import protect_literals


class JobTermOrigin(StrEnum):
    TERMBASE_APPROVED = "TERMBASE_APPROVED"
    USER_GLOSSARY = "USER_GLOSSARY"
    AUTO_EXTRACTED = "AUTO_EXTRACTED"
    AUTO_PROPOSED = "AUTO_PROPOSED"
    MANUAL = "MANUAL"


class ApprovalDestination(StrEnum):
    JOB_ONLY = "JOB_ONLY"
    PROJECT = "PROJECT"
    CLIENT = "CLIENT"
    GLOBAL = "GLOBAL"


@dataclass(frozen=True, slots=True)
class JobGlossaryTerm:
    job_term_id: str
    job_id: str
    source_term: str
    target_term: str
    source_language: str
    target_language: str
    status: TermStatus
    origin: JobTermOrigin
    scope: str
    domain: str | None
    occurrence_count: int
    source_file: str | None
    source_location: str | None
    source_context: str | None
    confidence: float | None
    reason: str
    notes: str
    termbase_term_id: str | None
    revision: int
    actor: str


@dataclass(frozen=True, slots=True)
class JobGlossaryFinding:
    code: str
    normalized_source: str
    detail: str


@dataclass(frozen=True, slots=True)
class JobGlossarySummary:
    total_entries: int
    approved_entries: int
    candidate_entries: int
    conflicts: int
    terms_without_target: int
    source_files: tuple[str, ...]
    revision: int
    fingerprint: str
    mandatory_fingerprint: str


@dataclass(frozen=True, slots=True)
class SourceGlossaryUnit:
    location: str
    text: str


@dataclass(frozen=True, slots=True)
class JobGlossarySource:
    artifact_id: str
    filename: str
    units: tuple[SourceGlossaryUnit, ...]


@dataclass(frozen=True, slots=True)
class CandidateOccurrence:
    source_artifact_id: str
    source_file: str
    source_location: str
    source_context: str
    count: int


@dataclass(frozen=True, slots=True)
class ExtractedCandidate:
    source_term: str
    normalized_source: str
    occurrence_count: int
    occurrences: tuple[CandidateOccurrence, ...]
    confidence: float
    reason: str


@dataclass(frozen=True, slots=True)
class CandidateExtractionConfig:
    minimum_occurrences: int = 3
    maximum_candidates: int = 250
    maximum_words: int = 4
    maximum_characters: int = 100
    maximum_contexts: int = 3


@dataclass(frozen=True, slots=True)
class GlossaryCandidateProposalItem:
    job_term_id: str
    source_term: str
    source_language: str
    target_language: str
    domain: str | None
    contexts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GlossaryCandidateProposalRequest:
    request_id: str
    items: tuple[GlossaryCandidateProposalItem, ...]
    approved_terms: tuple[tuple[str, str], ...] = ()
    schema_revision: str = "job-glossary-proposal-v1"


@dataclass(frozen=True, slots=True)
class GlossaryCandidateProposal:
    job_term_id: str
    proposed_target: str
    confidence: float | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class GlossaryCandidateProposalResponse:
    request_id: str
    proposals: tuple[GlossaryCandidateProposal, ...]


class GlossaryProposalProvider(Protocol):
    provider_id: str

    def propose(
        self, request: GlossaryCandidateProposalRequest
    ) -> GlossaryCandidateProposalResponse: ...


class MockGlossaryProposalProvider:
    provider_id = "mock-glossary"

    def __init__(self, mapping: dict[str, str] | None = None) -> None:
        self.mapping = mapping or {}
        self.requests: list[GlossaryCandidateProposalRequest] = []

    def propose(
        self, request: GlossaryCandidateProposalRequest
    ) -> GlossaryCandidateProposalResponse:
        self.requests.append(request)
        return GlossaryCandidateProposalResponse(
            request.request_id,
            tuple(
                GlossaryCandidateProposal(
                    item.job_term_id,
                    self.mapping.get(item.source_term, f"[PROPOSED] {item.source_term}"),
                    0.5,
                    "deterministic mock proposal",
                )
                for item in request.items
            ),
        )


def validate_private_glossary_smoke_gate(
    candidate_count: int, environment: Mapping[str, str] | None = None
) -> None:
    """Fail closed before a future private proposal provider is invoked."""
    values = environment if environment is not None else os.environ
    if values.get("ALLOW_PRIVATE_GLOSSARY_SMOKE") != "1" or not values.get("PROXYAPI_API_KEY"):
        raise PermissionError("private glossary smoke requires explicit gate and credential")
    if not 1 <= candidate_count <= 20:
        raise ValueError("private glossary smoke is limited to 1..20 candidates")


JOB_GLOSSARY_COLUMNS = (
    "term_id",
    "source_term",
    "target_term",
    "source_language",
    "target_language",
    "status",
    "origin",
    "scope",
    "domain",
    "occurrences",
    "source_file",
    "source_location",
    "source_context",
    "confidence",
    "reason",
    "notes",
)

_WORD = re.compile(r"[^\W\d_]+(?:[-–][^\W\d_]+)*", re.UNICODE)
_ACRONYM = re.compile(r"\b[А-ЯЁA-Z]{2,10}\b")
_MARKER = re.compile(r"\[\[TL_LITERAL:\d+\]\]")
_STOPWORDS = frozenset(
    "и в во на с со к ко по из за для от до при а но или что как это был была были быть "
    "его ее их не об о у мы вы они который которая которые также the a an and or of to in "
    "for on with by from is are was were this that as at".split()
)


class JobGlossaryExtractor:
    def __init__(self, config: CandidateExtractionConfig | None = None) -> None:
        self.config = config or CandidateExtractionConfig()

    def extract(self, sources: tuple[JobGlossarySource, ...]) -> tuple[ExtractedCandidate, ...]:
        source_counts: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
        representatives: dict[str, dict[tuple[str, str], tuple[str, str]]] = defaultdict(dict)
        spellings: dict[str, Counter[str]] = defaultdict(Counter)
        reasons: dict[str, str] = {}
        totals: Counter[str] = Counter()
        for source in sources:
            for unit in source.units:
                masked, _ = protect_literals(unit.text)
                masked = _MARKER.sub(" ", masked)
                words = _WORD.findall(unicodedata.normalize("NFKC", masked))
                location_counts: Counter[tuple[str, str]] = Counter()
                for acronym in _ACRONYM.findall(masked):
                    normalized = normalize_for_match(acronym)
                    if normalized not in _STOPWORDS:
                        location_counts[(normalized, acronym)] += 1
                        reasons[normalized] = "acronym"
                limit = min(self.config.maximum_words, 3)
                for size in range(2, limit + 1):
                    for index in range(0, len(words) - size + 1):
                        phrase_words = words[index : index + size]
                        normalized_words = [normalize_for_match(word) for word in phrase_words]
                        if normalized_words[0] in _STOPWORDS or normalized_words[-1] in _STOPWORDS:
                            continue
                        if (
                            sum(
                                word not in _STOPWORDS and len(word) >= 3
                                for word in normalized_words
                            )
                            < 2
                        ):
                            continue
                        phrase = " ".join(phrase_words)
                        if len(phrase) > self.config.maximum_characters:
                            continue
                        normalized = normalize_for_match(phrase)
                        location_counts[(normalized, phrase)] += 1
                        reasons.setdefault(normalized, "repeated multi-word phrase")
                for (normalized, spelling), count in location_counts.items():
                    totals[normalized] += count
                    spellings[normalized][spelling] += count
                    source_key = (source.artifact_id, source.filename)
                    source_counts[normalized][source_key] += count
                    if (
                        source_key not in representatives[normalized]
                        and len(representatives[normalized]) < self.config.maximum_contexts
                    ):
                        representatives[normalized][source_key] = (
                            unit.location,
                            _context(unit.text),
                        )
        ranked: list[ExtractedCandidate] = []
        for normalized, count in totals.items():
            is_acronym = reasons[normalized] == "acronym"
            if not is_acronym and count < self.config.minimum_occurrences:
                continue
            source_term = spellings[normalized].most_common(1)[0][0]
            confidence = min(0.95, (0.78 if is_acronym else 0.45) + min(count, 10) * 0.03)
            ranked.append(
                ExtractedCandidate(
                    source_term,
                    normalized,
                    count,
                    tuple(
                        CandidateOccurrence(
                            artifact_id,
                            filename,
                            representatives[normalized].get((artifact_id, filename), ("", ""))[0],
                            representatives[normalized].get((artifact_id, filename), ("", ""))[1],
                            source_count,
                        )
                        for (artifact_id, filename), source_count in sorted(
                            source_counts[normalized].items()
                        )
                    ),
                    confidence,
                    reasons[normalized],
                )
            )
        ranked.sort(
            key=lambda value: (
                -value.confidence,
                -value.occurrence_count,
                -len(value.normalized_source),
                value.normalized_source,
            )
        )
        return tuple(ranked[: self.config.maximum_candidates])


class JobGlossaryRepository:
    def __init__(self, store: LocalExecutionStore) -> None:
        self.store = store

    def entries(self, job_id: str) -> tuple[JobGlossaryTerm, ...]:
        rows = self.store.connection.execute(
            "SELECT * FROM job_glossary_terms WHERE job_id=? ORDER BY normalized_source, origin, job_term_id",
            (job_id,),
        )
        return tuple(_term_from_row(row) for row in rows)

    def get(self, job_term_id: str) -> JobGlossaryTerm:
        row = self.store.connection.execute(
            "SELECT * FROM job_glossary_terms WHERE job_term_id=?", (job_term_id,)
        ).fetchone()
        if row is None:
            raise KeyError(job_term_id)
        return _term_from_row(row)

    def findings(self, job_id: str) -> tuple[JobGlossaryFinding, ...]:
        rows = self.store.connection.execute(
            "SELECT code, normalized_source, detail FROM job_glossary_findings WHERE job_id=? ORDER BY code, normalized_source, detail",
            (job_id,),
        )
        return tuple(JobGlossaryFinding(*row) for row in rows)

    def summary(self, job_id: str) -> JobGlossarySummary:
        row = self.store.connection.execute(
            "SELECT * FROM job_glossaries WHERE job_id=?", (job_id,)
        ).fetchone()
        if row is None:
            raise KeyError(job_id)
        entries = self.entries(job_id)
        files = tuple(
            value[0]
            for value in self.store.connection.execute(
                """SELECT DISTINCT o.source_file FROM job_glossary_occurrences o
                   JOIN job_glossary_terms t ON t.job_term_id=o.job_term_id
                   WHERE t.job_id=? ORDER BY o.source_file""",
                (job_id,),
            )
        )
        return JobGlossarySummary(
            len(entries),
            sum(term.status is TermStatus.APPROVED for term in entries),
            sum(term.status is TermStatus.CANDIDATE for term in entries),
            len(self.findings(job_id)),
            sum(not term.target_term for term in entries),
            files,
            row["revision"],
            row["fingerprint"],
            row["mandatory_fingerprint"],
        )

    def artifact_id(self, job_id: str) -> str | None:
        row = self.store.connection.execute(
            "SELECT artifact_id FROM job_glossaries WHERE job_id=?", (job_id,)
        ).fetchone()
        return row[0] if row else None

    def mandatory_entries(self, job_id: str) -> tuple[TermEntry, ...]:
        conflicts = self.findings(job_id)
        blocking = tuple(
            f for f in conflicts if f.code.startswith("JOB_TERM_") and "CONFLICT" in f.code
        )
        if blocking:
            raise TerminologyConflictError(
                "job glossary contains unresolved approved conflicts: "
                + ";".join(finding.detail for finding in blocking)
            )
        job = self.store.get_job(job_id)
        result = []
        for term in self.entries(job_id):
            if (
                term.status is not TermStatus.APPROVED
                or term.origin is JobTermOrigin.TERMBASE_APPROVED
            ):
                continue
            if term.termbase_term_id:
                continue
            result.append(
                TermEntry(
                    f"job:{term.job_term_id}",
                    term.source_language,
                    term.target_language,
                    term.source_term,
                    term.target_term,
                    TermScope.PROJECT,
                    domain=term.domain,
                    status=TermStatus.APPROVED,
                    notes=term.notes,
                    revision=term.revision,
                    scope_id=job.job_id,
                )
            )
        return tuple(result)


class JobGlossaryService:
    def __init__(
        self,
        store: LocalExecutionStore,
        artifacts: ArtifactStore | None = None,
        extractor: JobGlossaryExtractor | None = None,
    ) -> None:
        self.store = store
        self.repository = JobGlossaryRepository(store)
        self.artifacts = artifacts
        self.extractor = extractor or JobGlossaryExtractor()

    def prepare(
        self,
        job_id: str,
        sources: tuple[JobGlossarySource, ...],
        supplied_glossary: Path | None = None,
    ) -> JobGlossarySummary:
        job = self.store.get_job(job_id)
        context = TerminologyContext(
            job.source_language,
            job.target_language,
            job.project_id,
            job.client_id,
            job.domain,
        )
        approved = SQLiteTermRepository(self.store).effective_entries(context)
        supplied: tuple[TermEntry, ...] = ()
        if supplied_glossary is not None:
            supplied, findings = import_xlsx(supplied_glossary)
            if findings:
                raise ValueError("; ".join(findings))
        candidates = self.extractor.extract(sources)
        before = self.repository.summary(job_id).fingerprint
        with self.store.transaction():
            for entry in approved:
                self._upsert_termbase(job_id, entry)
            for entry in supplied:
                self._upsert_supplied(job_id, entry, supplied_glossary.name)
            self._refresh_conflicts(job_id)
            for candidate in candidates:
                approved_term = self._effective_approved(job_id, candidate.normalized_source)
                if approved_term is None:
                    term_id = self._upsert_candidate(job_id, job, candidate)
                else:
                    term_id = approved_term.job_term_id
                self._upsert_occurrences(term_id, candidate.occurrences)
            self._refresh_counts(job_id)
            self._refresh_conflicts(job_id)
            self._refresh_glossary(job_id, before, prepared=True)
        if self.artifacts is not None:
            self._publish(job_id)
        return self.repository.summary(job_id)

    def propose(self, job_id: str, provider: GlossaryProposalProvider, limit: int = 20) -> int:
        candidates = tuple(
            term
            for term in self.repository.entries(job_id)
            if term.status is TermStatus.CANDIDATE and not term.target_term
        )[:limit]
        if not candidates:
            return 0
        request = GlossaryCandidateProposalRequest(
            str(uuid.uuid4()),
            tuple(
                GlossaryCandidateProposalItem(
                    term.job_term_id,
                    term.source_term,
                    term.source_language,
                    term.target_language,
                    term.domain,
                    (term.source_context,) if term.source_context else (),
                )
                for term in candidates
            ),
            tuple(
                (term.source_term, term.target_term)
                for term in self.repository.entries(job_id)
                if term.status is TermStatus.APPROVED
            ),
        )
        response = provider.propose(request)
        if response.request_id != request.request_id:
            raise ValueError("proposal response identity mismatch")
        expected = {term.job_term_id for term in candidates}
        actual = [proposal.job_term_id for proposal in response.proposals]
        if set(actual) != expected or len(actual) != len(set(actual)):
            raise ValueError("proposal response terms are missing, duplicate or unknown")
        before = self.repository.summary(job_id).fingerprint
        with self.store.transaction():
            for proposal in response.proposals:
                if not proposal.proposed_target.strip():
                    raise ValueError("empty proposed target")
                self._update_term(
                    proposal.job_term_id,
                    target_term=proposal.proposed_target.strip(),
                    status=TermStatus.CANDIDATE,
                    origin=JobTermOrigin.AUTO_PROPOSED,
                    confidence=proposal.confidence,
                    reason=proposal.reason,
                    actor="AI_PROPOSAL",
                    action="proposed",
                )
            self._refresh_glossary(job_id, before)
        if self.artifacts is not None:
            self._publish(job_id)
        return len(candidates)

    def edit(self, job_term_id: str, target_term: str, actor: str = "USER_EDIT") -> None:
        term = self.repository.get(job_term_id)
        before = self.repository.summary(term.job_id).fingerprint
        with self.store.transaction():
            self._update_term(
                job_term_id,
                target_term=target_term.strip(),
                status=TermStatus.CANDIDATE,
                origin=JobTermOrigin.MANUAL,
                actor=actor,
                action="edited",
            )
            self._refresh_glossary(term.job_id, before)

    def reject(self, job_term_id: str, actor: str = "USER_EDIT") -> None:
        term = self.repository.get(job_term_id)
        before = self.repository.summary(term.job_id).fingerprint
        with self.store.transaction():
            self._update_term(
                job_term_id,
                status=TermStatus.REJECTED,
                actor=actor,
                action="rejected",
            )
            self._refresh_glossary(term.job_id, before)

    def add_manual(
        self,
        job_id: str,
        source_term: str,
        target_term: str = "",
        actor: str = "USER_EDIT",
    ) -> str:
        job = self.store.get_job(job_id)
        before = self.repository.summary(job_id).fingerprint
        term_id = str(uuid.uuid4())
        now = _now()
        with self.store.transaction():
            self.store.connection.execute(
                """INSERT INTO job_glossary_terms VALUES (
                   ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0,
                   NULL, NULL, NULL, NULL, 'manual term', '', NULL, ?, 1, ?, ?)""",
                (
                    term_id,
                    job_id,
                    f"MANUAL:{term_id}",
                    normalize_for_match(source_term),
                    source_term.strip(),
                    target_term.strip(),
                    job.source_language,
                    job.target_language,
                    TermStatus.CANDIDATE,
                    JobTermOrigin.MANUAL,
                    ApprovalDestination.JOB_ONLY,
                    job.domain,
                    actor,
                    now,
                    now,
                ),
            )
            self._history(term_id, "created", actor)
            self._refresh_glossary(job_id, before)
        return term_id

    def approve(
        self,
        job_term_id: str,
        destination: ApprovalDestination = ApprovalDestination.JOB_ONLY,
        actor: str = "USER_EDIT",
    ) -> None:
        term = self.repository.get(job_term_id)
        if not term.target_term:
            raise ValueError("approved job term requires a target")
        job = self.store.get_job(term.job_id)
        linked: str | None = None
        promoted_entry: TermEntry | None = None
        if destination is not ApprovalDestination.JOB_ONLY:
            scope = TermScope(destination.value)
            scope_id = None
            if scope is TermScope.PROJECT:
                scope_id = job.project_id
            elif scope is TermScope.CLIENT:
                scope_id = job.client_id
            if scope is not TermScope.GLOBAL and not scope_id:
                raise ValueError(f"job has no {scope.value.lower()} identity")
            linked = f"job-promotion:{job_term_id}:{destination.value}"
            promoted_entry = TermEntry(
                linked,
                term.source_language,
                term.target_language,
                term.source_term,
                term.target_term,
                scope,
                domain=term.domain,
                status=TermStatus.APPROVED,
                notes=f"promoted from job {term.job_id}",
                scope_id=scope_id,
            )
        before = self.repository.summary(term.job_id).fingerprint
        with self.store.transaction():
            if promoted_entry is not None:
                SQLiteTermRepository(self.store).save_all(
                    (promoted_entry,), _existing_transaction=True
                )
            self._update_term(
                job_term_id,
                status=TermStatus.APPROVED,
                scope=destination.value,
                termbase_term_id=linked,
                actor=actor,
                action=f"approved:{destination.value}",
            )
            self._refresh_conflicts(term.job_id)
            self._refresh_glossary(term.job_id, before)

    def export_xlsx(self, job_id: str, path: Path) -> None:
        path.write_bytes(self.export_xlsx_bytes(job_id))

    def export_xlsx_bytes(self, job_id: str) -> bytes:
        workbook = Workbook()
        workbook.properties.created = datetime(2000, 1, 1)
        workbook.properties.modified = datetime(2000, 1, 1)
        entries = self.repository.entries(job_id)
        sheet = workbook.active
        sheet.title = "Job Glossary"
        sheet.append(JOB_GLOSSARY_COLUMNS)
        for term in entries:
            sheet.append(
                (
                    term.job_term_id,
                    term.source_term,
                    term.target_term,
                    term.source_language,
                    term.target_language,
                    term.status,
                    term.origin,
                    term.scope,
                    term.domain or "",
                    term.occurrence_count,
                    term.source_file or "",
                    term.source_location or "",
                    term.source_context or "",
                    term.confidence,
                    term.reason,
                    term.notes,
                )
            )
        by_language: dict[str, list[JobGlossaryTerm]] = defaultdict(list)
        for term in entries:
            by_language[term.target_language].append(term)
        for language, terms in sorted(by_language.items()):
            language_sheet = workbook.create_sheet(_language_sheet_title(language))
            language_sheet.append(JOB_GLOSSARY_COLUMNS)
            for term in terms:
                language_sheet.append(
                    (
                        term.job_term_id,
                        term.source_term,
                        term.target_term,
                        term.source_language,
                        term.target_language,
                        term.status,
                        term.origin,
                        term.scope,
                        term.domain or "",
                        term.occurrence_count,
                        term.source_file or "",
                        term.source_location or "",
                        term.source_context or "",
                        term.confidence,
                        term.reason,
                        term.notes,
                    )
                )
        review = workbook.create_sheet("Review Findings")
        review.append(("code", "normalized_source", "detail"))
        for finding in self.repository.findings(job_id):
            review.append((finding.code, finding.normalized_source, finding.detail))
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()

    def import_reviewed_xlsx(self, job_id: str, path: Path, actor: str = "USER_IMPORT") -> None:
        rows, findings = parse_reviewed_xlsx(path)
        if findings:
            raise ValueError("; ".join(findings))
        known = {term.job_term_id: term for term in self.repository.entries(job_id)}
        if set(row["term_id"] for row in rows) != set(known):
            raise ValueError("review workbook term IDs do not match the durable job glossary")
        before = self.repository.summary(job_id).fingerprint
        with self.store.transaction():
            for row in rows:
                term = known[row["term_id"]]
                if row["source_term"] != term.source_term:
                    raise ValueError("review workbook cannot change source terms")
                self._update_term(
                    term.job_term_id,
                    target_term=row["target_term"],
                    status=TermStatus(row["status"]),
                    scope=row["scope"],
                    notes=row["notes"],
                    actor=actor,
                    action="review_import",
                )
            self._refresh_conflicts(job_id)
            self._refresh_glossary(job_id, before)
        if self.artifacts is not None:
            self._publish(job_id)

    def _upsert_termbase(self, job_id: str, entry: TermEntry) -> None:
        merge_key = f"TERMBASE:{entry.term_id}"
        self._insert_or_update(
            job_id,
            merge_key,
            entry.source_term,
            entry.approved_target,
            entry.source_language,
            entry.target_language,
            TermStatus.APPROVED,
            JobTermOrigin.TERMBASE_APPROVED,
            entry.scope.value,
            entry.domain,
            "effective approved TermBase",
            entry.notes,
            entry.term_id,
            "TERMBASE",
        )

    def _upsert_supplied(self, job_id: str, entry: TermEntry, filename: str) -> None:
        self._insert_or_update(
            job_id,
            f"USER:{entry.term_id}",
            entry.source_term,
            entry.approved_target,
            entry.source_language,
            entry.target_language,
            entry.status,
            JobTermOrigin.USER_GLOSSARY,
            entry.scope.value,
            entry.domain,
            "provided canonical glossary",
            entry.notes,
            None,
            "USER_IMPORT",
            source_file=filename,
        )
        job = self.store.get_job(job_id)
        if (
            entry.scope is TermScope.PROJECT
            and (job.project_id is None or entry.scope_id != job.project_id)
        ) or (
            entry.scope is TermScope.CLIENT
            and (job.client_id is None or entry.scope_id != job.client_id)
        ):
            self._finding(
                job_id,
                "JOB_TERM_SCOPE_CONFLICT",
                normalize_for_match(entry.source_term),
                entry.term_id,
            )

    def _upsert_candidate(self, job_id: str, job, candidate: ExtractedCandidate) -> str:
        merge_key = f"AUTO:{candidate.normalized_source}"
        existing = self.store.connection.execute(
            "SELECT job_term_id FROM job_glossary_terms WHERE job_id=? AND merge_key=?",
            (job_id, merge_key),
        ).fetchone()
        if existing is not None:
            return existing[0]
        return self._insert_or_update(
            job_id,
            merge_key,
            candidate.source_term,
            "",
            job.source_language,
            job.target_language,
            TermStatus.CANDIDATE,
            JobTermOrigin.AUTO_EXTRACTED,
            ApprovalDestination.JOB_ONLY,
            job.domain,
            candidate.reason,
            "",
            None,
            "AUTO_EXTRACTOR",
            confidence=candidate.confidence,
        )

    def _insert_or_update(
        self,
        job_id: str,
        merge_key: str,
        source_term: str,
        target_term: str,
        source_language: str,
        target_language: str,
        status: TermStatus,
        origin: JobTermOrigin,
        scope: str,
        domain: str | None,
        reason: str,
        notes: str,
        termbase_term_id: str | None,
        actor: str,
        *,
        source_file: str | None = None,
        confidence: float | None = None,
    ) -> str:
        row = self.store.connection.execute(
            "SELECT * FROM job_glossary_terms WHERE job_id=? AND merge_key=?",
            (job_id, merge_key),
        ).fetchone()
        now = _now()
        if row is not None:
            fields = (
                source_term,
                target_term,
                status.value,
                origin.value,
                scope,
                domain,
                source_file,
                confidence,
                reason,
                notes,
                termbase_term_id,
            )
            old = tuple(
                row[key]
                for key in (
                    "source_term",
                    "target_term",
                    "status",
                    "origin",
                    "scope",
                    "domain",
                    "source_file",
                    "confidence",
                    "reason",
                    "notes",
                    "termbase_term_id",
                )
            )
            if fields != old:
                revision = row["revision"] + 1
                self.store.connection.execute(
                    """UPDATE job_glossary_terms SET source_term=?, target_term=?, status=?,
                       origin=?, scope=?, domain=?, source_file=COALESCE(?,source_file),
                       confidence=?, reason=?, notes=?, termbase_term_id=?, actor=?, revision=?,
                       updated_at=? WHERE job_term_id=?""",
                    (
                        *fields[:6],
                        source_file,
                        *fields[7:],
                        actor,
                        revision,
                        now,
                        row["job_term_id"],
                    ),
                )
                self._history(row["job_term_id"], "source_refresh", actor)
            return row["job_term_id"]
        term_id = str(uuid.uuid4())
        self.store.connection.execute(
            """INSERT INTO job_glossary_terms(
               job_term_id, job_id, merge_key, normalized_source, source_term, target_term,
               source_language, target_language, status, origin, scope, domain, occurrence_count,
               source_file, source_location, source_context, confidence, reason, notes,
               termbase_term_id, actor, revision, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, NULL, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (
                term_id,
                job_id,
                merge_key,
                normalize_for_match(source_term),
                source_term,
                target_term,
                source_language,
                target_language,
                status.value,
                origin.value,
                str(scope),
                domain,
                source_file,
                confidence,
                reason,
                notes,
                termbase_term_id,
                actor,
                now,
                now,
            ),
        )
        self._history(term_id, "created", actor)
        return term_id

    def _effective_approved(self, job_id: str, normalized_source: str) -> JobGlossaryTerm | None:
        terms = tuple(
            term
            for term in self.repository.entries(job_id)
            if normalize_for_match(term.source_term) == normalized_source
            and term.status is TermStatus.APPROVED
        )
        if not terms:
            return None
        rank = {"JOB_ONLY": 4, "PROJECT": 3, "CLIENT": 2, "GLOBAL": 1}
        top = max(rank.get(term.scope, 0) for term in terms)
        winners = tuple(term for term in terms if rank.get(term.scope, 0) == top)
        if len({term.target_term for term in winners}) != 1:
            return None
        return sorted(winners, key=lambda term: term.job_term_id)[0]

    def _upsert_occurrences(
        self, job_term_id: str, occurrences: tuple[CandidateOccurrence, ...]
    ) -> None:
        for occurrence in occurrences:
            self.store.connection.execute(
                """INSERT INTO job_glossary_occurrences VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(job_term_id, source_artifact_id, source_location) DO UPDATE SET
                     source_context=excluded.source_context,
                     occurrence_count=excluded.occurrence_count""",
                (
                    job_term_id,
                    occurrence.source_artifact_id,
                    occurrence.source_file,
                    occurrence.source_location,
                    occurrence.source_context,
                    occurrence.count,
                ),
            )

    def _refresh_counts(self, job_id: str) -> None:
        rows = self.store.connection.execute(
            "SELECT job_term_id FROM job_glossary_terms WHERE job_id=?", (job_id,)
        )
        for row in rows:
            occurrence = self.store.connection.execute(
                """SELECT COALESCE(SUM(occurrence_count),0), MIN(source_file),
                          MIN(source_location), MIN(source_context)
                   FROM job_glossary_occurrences WHERE job_term_id=?""",
                (row[0],),
            ).fetchone()
            self.store.connection.execute(
                """UPDATE job_glossary_terms SET occurrence_count=?,
                   source_file=COALESCE(?,source_file), source_location=COALESCE(?,source_location),
                   source_context=COALESCE(?,source_context) WHERE job_term_id=?""",
                (*occurrence, row[0]),
            )

    def _refresh_conflicts(self, job_id: str) -> None:
        self.store.connection.execute(
            """DELETE FROM job_glossary_findings WHERE job_id=? AND code IN (
               'JOB_TERM_APPROVED_CONFLICT', 'JOB_TERM_PROVIDED_CONFLICT',
               'JOB_TERM_INVALID_TARGET')""",
            (job_id,),
        )
        grouped: dict[str, list[JobGlossaryTerm]] = defaultdict(list)
        for term in self.repository.entries(job_id):
            if term.status is TermStatus.APPROVED:
                grouped[normalize_for_match(term.source_term)].append(term)
            if term.status is TermStatus.APPROVED and not term.target_term:
                self._finding(
                    job_id,
                    "JOB_TERM_INVALID_TARGET",
                    normalize_for_match(term.source_term),
                    term.job_term_id,
                )
        for normalized, terms in grouped.items():
            rank = {"JOB_ONLY": 4, "PROJECT": 3, "CLIENT": 2, "GLOBAL": 1}
            highest = max(rank.get(term.scope, 0) for term in terms)
            winners = tuple(term for term in terms if rank.get(term.scope, 0) == highest)
            targets = {normalize_for_match(term.target_term) for term in winners}
            if len(targets) <= 1:
                continue
            origins = {term.origin for term in winners}
            code = (
                "JOB_TERM_APPROVED_CONFLICT"
                if JobTermOrigin.TERMBASE_APPROVED in origins
                else "JOB_TERM_PROVIDED_CONFLICT"
            )
            self._finding(
                job_id,
                code,
                normalized,
                ",".join(sorted(term.termbase_term_id or term.job_term_id for term in winners)),
            )

    def _finding(self, job_id: str, code: str, normalized: str, detail: str) -> None:
        self.store.connection.execute(
            """INSERT OR IGNORE INTO job_glossary_findings VALUES (?, ?, ?, ?, ?, ?)""",
            (str(uuid.uuid4()), job_id, code, normalized, detail, _now()),
        )

    def _update_term(self, job_term_id: str, *, action: str, actor: str, **changes) -> None:
        row = self.store.connection.execute(
            "SELECT * FROM job_glossary_terms WHERE job_term_id=?", (job_term_id,)
        ).fetchone()
        if row is None:
            raise KeyError(job_term_id)
        allowed = {
            "target_term",
            "status",
            "origin",
            "scope",
            "notes",
            "confidence",
            "reason",
            "termbase_term_id",
        }
        if not set(changes) <= allowed:
            raise ValueError("unsupported job term update")
        values = {
            key: (value.value if isinstance(value, StrEnum) else value)
            for key, value in changes.items()
        }
        revision = row["revision"] + 1
        assignments = ", ".join(f"{key}=?" for key in values)
        self.store.connection.execute(
            f"UPDATE job_glossary_terms SET {assignments}, actor=?, revision=?, updated_at=? WHERE job_term_id=?",
            (*values.values(), actor, revision, _now(), job_term_id),
        )
        self._history(job_term_id, action, actor)

    def _history(self, job_term_id: str, action: str, actor: str) -> None:
        row = self.store.connection.execute(
            "SELECT * FROM job_glossary_terms WHERE job_term_id=?", (job_term_id,)
        ).fetchone()
        payload = json.dumps(dict(row), sort_keys=True, default=str)
        self.store.connection.execute(
            "INSERT INTO job_glossary_history VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), job_term_id, row["revision"], action, actor, payload, _now()),
        )

    def _refresh_glossary(self, job_id: str, previous: str, prepared: bool = False) -> None:
        fingerprint = _glossary_fingerprint(
            self.repository.entries(job_id), self.repository.findings(job_id)
        )
        mandatory = _mandatory_fingerprint(self.repository.entries(job_id))
        now = _now()
        self.store.connection.execute(
            """UPDATE job_glossaries SET revision=revision+?, fingerprint=?,
               mandatory_fingerprint=?, prepared_at=CASE WHEN ? THEN ? ELSE prepared_at END,
               updated_at=? WHERE job_id=?""",
            (int(fingerprint != previous), fingerprint, mandatory, int(prepared), now, now, job_id),
        )

    def _publish(self, job_id: str) -> None:
        if self.artifacts is None:
            return
        stored = self.artifacts.store_bytes(self.export_xlsx_bytes(job_id))
        artifact = self.store.register_artifact(
            role="job_glossary",
            content_sha256=stored.content_sha256,
            byte_size=stored.byte_size,
            storage_path=stored.path,
            original_filename="job_glossary.xlsx",
            detected_format="xlsx",
            parent_artifact_id=self.store.get_job(job_id).source_artifact_id,
        )
        self.store.link_job_artifact(job_id, "job_glossary", artifact.artifact_id)
        with self.store.transaction():
            self.store.connection.execute(
                "UPDATE job_glossaries SET artifact_id=?, updated_at=? WHERE job_id=?",
                (artifact.artifact_id, _now(), job_id),
            )


def parse_reviewed_xlsx(path: Path) -> tuple[tuple[dict[str, str], ...], tuple[str, ...]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook["Job Glossary"] if "Job Glossary" in workbook.sheetnames else workbook.active
    rows = sheet.iter_rows(values_only=True)
    headers = tuple(str(value or "").strip() for value in next(rows, ()))
    missing = tuple(column for column in JOB_GLOSSARY_COLUMNS if column not in headers)
    if missing:
        return (), tuple(f"JOB-XLSX-001 missing column {column}" for column in missing)
    parsed, findings, seen = [], [], set()
    for number, values in enumerate(rows, 2):
        data = {key: value for key, value in zip(headers, values, strict=False)}
        try:
            term_id = str(data["term_id"] or "").strip()
            source = str(data["source_term"] or "").strip()
            target = str(data["target_term"] or "").strip()
            status = TermStatus(str(data["status"] or ""))
            origin = JobTermOrigin(str(data["origin"] or ""))
            scope = str(data["scope"] or "")
            if not term_id or term_id in seen or not source:
                raise ValueError("duplicate/empty term ID or source")
            if status is TermStatus.APPROVED and not target:
                raise ValueError("approved target required")
            if scope not in {item.value for item in ApprovalDestination} | {
                item.value for item in TermScope
            }:
                raise ValueError("invalid scope")
            seen.add(term_id)
            parsed.append(
                {
                    "term_id": term_id,
                    "source_term": source,
                    "target_term": target,
                    "status": status.value,
                    "origin": origin.value,
                    "scope": scope,
                    "notes": str(data["notes"] or ""),
                }
            )
        except (TypeError, ValueError) as exc:
            findings.append(f"JOB-XLSX-002 row {number}: {exc}")
    return tuple(parsed), tuple(findings)


def _term_from_row(row) -> JobGlossaryTerm:
    return JobGlossaryTerm(
        row["job_term_id"],
        row["job_id"],
        row["source_term"],
        row["target_term"],
        row["source_language"],
        row["target_language"],
        TermStatus(row["status"]),
        JobTermOrigin(row["origin"]),
        row["scope"],
        row["domain"],
        row["occurrence_count"],
        row["source_file"],
        row["source_location"],
        row["source_context"],
        row["confidence"],
        row["reason"],
        row["notes"],
        row["termbase_term_id"],
        row["revision"],
        row["actor"],
    )


def _context(value: str) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    return value[:240]


def _language_sheet_title(language: str) -> str:
    slug = (language or "unknown").strip().upper()
    return f"Glossary {slug}"[:31]


def _glossary_fingerprint(
    terms: tuple[JobGlossaryTerm, ...], findings: tuple[JobGlossaryFinding, ...]
) -> str:
    material = [
        "\x1f".join(
            (
                term.job_term_id,
                term.source_term,
                term.target_term,
                term.status,
                term.origin,
                term.scope,
                str(term.occurrence_count),
                str(term.revision),
            )
        )
        for term in terms
    ]
    material.extend(
        f"{finding.code}:{finding.normalized_source}:{finding.detail}" for finding in findings
    )
    return sha256("\x1e".join(material).encode()).hexdigest()


def _mandatory_fingerprint(terms: tuple[JobGlossaryTerm, ...]) -> str:
    material = tuple(
        sorted(
            f"{term.job_term_id}:{normalize_for_match(term.source_term)}:{term.target_term}:{term.scope}:{term.revision}"
            for term in terms
            if term.status is TermStatus.APPROVED
        )
    )
    return sha256("\x1f".join(material).encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")
