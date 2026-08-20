"""Conservative local TermBase: term rules are never translation memory."""

from __future__ import annotations

import json
import re
import unicodedata
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from translink.persistence import LocalExecutionStore


class TermStatus(StrEnum):
    CANDIDATE = "CANDIDATE"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RETIRED = "RETIRED"


class TermScope(StrEnum):
    GLOBAL = "GLOBAL"
    CLIENT = "CLIENT"
    PROJECT = "PROJECT"


@dataclass(frozen=True, slots=True)
class TermEntry:
    term_id: str
    source_language: str
    target_language: str
    source_term: str
    approved_target: str
    scope: TermScope
    domain: str | None = None
    case_policy: str = "INSENSITIVE"
    match_policy: str = "EXACT"
    status: TermStatus = TermStatus.CANDIDATE
    notes: str = ""
    revision: int = 1
    scope_id: str | None = None


@dataclass(frozen=True, slots=True)
class TermMatch:
    term: TermEntry
    start: int
    end: int
    priority: int


@dataclass(frozen=True, slots=True)
class TerminologyContext:
    source_language: str
    target_language: str
    project_id: str | None = None
    client_id: str | None = None
    domain: str | None = None


@dataclass(frozen=True, slots=True)
class TerminologyConflict:
    normalized_source: str
    scope: TermScope
    scope_id: str | None
    term_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TerminologyResolution:
    matches: tuple[TermMatch, ...]
    conflicts: tuple[TerminologyConflict, ...]
    fingerprint: str
    term_ids: tuple[str, ...]


def normalize_for_match(value: str, case_policy: str = "INSENSITIVE") -> str:
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value.casefold() if case_policy == "INSENSITIVE" else value


class TermBase:
    """In-memory indexed resolver; a persistence adapter can hydrate these entries."""

    def __init__(self, entries: tuple[TermEntry, ...] = ()) -> None:
        self._entries = tuple(entries)

    def add(self, entry: TermEntry) -> None:
        if entry.status is TermStatus.APPROVED and not entry.approved_target:
            raise ValueError("approved term requires an approved target")
        self._entries = (*self._entries, entry)

    def resolve(
        self, source: str, source_language: str, target_language: str, scopes: tuple[TermScope, ...]
    ) -> tuple[TermMatch, ...]:
        rank = {scope: len(scopes) - index for index, scope in enumerate(scopes)}
        candidates = [
            entry
            for entry in self._entries
            if entry.status is TermStatus.APPROVED
            and entry.source_language == source_language
            and entry.target_language == target_language
            and entry.scope in rank
        ]
        grouped: dict[tuple[str, TermScope], list[TermEntry]] = {}
        for entry in candidates:
            grouped.setdefault(
                (normalize_for_match(entry.source_term, entry.case_policy), entry.scope), []
            ).append(entry)
        conflicts = {
            key for key, values in grouped.items() if len({v.approved_target for v in values}) > 1
        }
        matches: list[TermMatch] = []
        normalized = normalize_for_match(source)
        for entry in candidates:
            key = (normalize_for_match(entry.source_term, entry.case_policy), entry.scope)
            if key in conflicts:
                continue
            position = normalized.find(key[0])
            if position >= 0:
                matches.append(
                    TermMatch(entry, position, position + len(key[0]), rank[entry.scope])
                )
        matches.sort(key=lambda item: (-item.priority, -(item.end - item.start), item.term.term_id))
        selected: list[TermMatch] = []
        for match in matches:
            if not any(match.start < old.end and old.start < match.end for old in selected):
                selected.append(match)
        return tuple(selected)

    def conflicts(
        self, source_language: str, target_language: str, scope: TermScope
    ) -> tuple[str, ...]:
        grouped: dict[str, set[str]] = {}
        for entry in self._entries:
            if entry.status is TermStatus.APPROVED and (
                entry.source_language,
                entry.target_language,
                entry.scope,
            ) == (source_language, target_language, scope):
                grouped.setdefault(normalize_for_match(entry.source_term), set()).add(
                    entry.approved_target
                )
        return tuple(sorted(key for key, targets in grouped.items() if len(targets) > 1))


def terminology_fingerprint(matches: tuple[TermMatch, ...]) -> str:
    material = "\x1f".join(
        f"{term.term_id}:{term.revision}:{normalize_for_match(term.source_term, term.case_policy)}:"
        f"{term.approved_target}:{term.scope}:{term.scope_id or ''}"
        for term in sorted((match.term for match in matches), key=lambda item: item.term_id)
    )
    return sha256(material.encode()).hexdigest()


class SQLiteTermRepository:
    """Small repository over the existing local execution SQLite connection."""

    def __init__(self, store: LocalExecutionStore) -> None:
        self.store = store

    def save_all(
        self, entries: tuple[TermEntry, ...], *, _existing_transaction: bool = False
    ) -> None:
        for entry in entries:
            _validate_entry(entry)
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        transaction = nullcontext() if _existing_transaction else self.store.transaction()
        with transaction:
            for entry in entries:
                old = self.store.connection.execute(
                    "SELECT * FROM terminology_entries WHERE term_id=?", (entry.term_id,)
                ).fetchone()
                revision = (old["revision"] + 1) if old else max(1, entry.revision)
                values = (
                    entry.source_language,
                    entry.target_language,
                    entry.source_term,
                    entry.approved_target,
                    entry.scope,
                    entry.scope_id,
                    entry.domain,
                    entry.status,
                    entry.case_policy,
                    entry.match_policy,
                    entry.notes,
                    revision,
                )
                if old is None:
                    self.store.connection.execute(
                        """INSERT INTO terminology_entries(
                           term_id, source_language, target_language, source_term,
                           approved_target, scope, scope_id, domain, status, case_policy,
                           match_policy, notes, revision, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (entry.term_id, *values, now, now),
                    )
                else:
                    self.store.connection.execute(
                        """UPDATE terminology_entries SET
                           source_language=?, target_language=?, source_term=?, approved_target=?,
                           scope=?, scope_id=?, domain=?, status=?, case_policy=?, match_policy=?,
                           notes=?, revision=?, updated_at=? WHERE term_id=?""",
                        (*values, now, entry.term_id),
                    )
                payload = json.dumps(
                    {
                        "term_id": entry.term_id,
                        "source_language": entry.source_language,
                        "target_language": entry.target_language,
                        "source_term": entry.source_term,
                        "approved_target": entry.approved_target,
                        "scope": entry.scope,
                        "scope_id": entry.scope_id,
                        "domain": entry.domain,
                        "status": entry.status,
                        "case_policy": entry.case_policy,
                        "match_policy": entry.match_policy,
                        "notes": entry.notes,
                        "revision": revision,
                    },
                    sort_keys=True,
                )
                self.store.connection.execute(
                    "INSERT INTO terminology_history VALUES (?,?,?, ?,?)",
                    (
                        sha256(f"{entry.term_id}:{revision}:{now}".encode()).hexdigest(),
                        entry.term_id,
                        revision,
                        payload,
                        now,
                    ),
                )

    def entries(self) -> tuple[TermEntry, ...]:
        rows = self.store.connection.execute("SELECT * FROM terminology_entries ORDER BY term_id")
        return tuple(
            TermEntry(
                r["term_id"],
                r["source_language"],
                r["target_language"],
                r["source_term"],
                r["approved_target"],
                TermScope(r["scope"]),
                r["domain"],
                r["case_policy"],
                r["match_policy"],
                TermStatus(r["status"]),
                r["notes"],
                r["revision"],
                r["scope_id"],
            )
            for r in rows
        )

    def effective_entries(self, context: TerminologyContext) -> tuple[TermEntry, ...]:
        rows = self.store.connection.execute(
            """SELECT * FROM terminology_entries
               WHERE source_language=? AND target_language=? AND status='APPROVED'
               ORDER BY term_id""",
            (context.source_language, context.target_language),
        )
        entries = (_entry_from_row(row) for row in rows)
        return tuple(
            entry
            for entry in entries
            if _scope_applies(entry, context)
            and (entry.domain is None or entry.domain == context.domain)
        )

    def history(self, term_id: str) -> tuple[dict[str, object], ...]:
        rows = self.store.connection.execute(
            "SELECT payload_json FROM terminology_history WHERE term_id=? ORDER BY revision",
            (term_id,),
        )
        return tuple(json.loads(row[0]) for row in rows)


class TerminologyService:
    """Job-scoped approved-term snapshot backed by the local repository."""

    def __init__(
        self,
        repository: SQLiteTermRepository,
        context: TerminologyContext,
        additional_entries: tuple[TermEntry, ...] = (),
    ) -> None:
        self.context = context
        self.entries = (*repository.effective_entries(context), *additional_entries)
        self.termbase = TermBase(self.entries)

    def resolve(self, source: str) -> TerminologyResolution:
        relevant = [entry for entry in self.entries if _contains(source, entry)]
        grouped: dict[tuple[str, TermScope, str | None], list[TermEntry]] = {}
        for entry in relevant:
            grouped.setdefault(
                (
                    normalize_for_match(entry.source_term, entry.case_policy),
                    entry.scope,
                    entry.scope_id,
                ),
                [],
            ).append(entry)
        conflicts = tuple(
            TerminologyConflict(key[0], key[1], key[2], tuple(sorted(e.term_id for e in values)))
            for key, values in sorted(grouped.items(), key=lambda item: str(item[0]))
            if len({entry.approved_target for entry in values}) > 1
        )
        conflict_ids = {term_id for conflict in conflicts for term_id in conflict.term_ids}
        usable = tuple(entry for entry in self.entries if entry.term_id not in conflict_ids)
        matches = TermBase(usable).resolve(
            source,
            self.context.source_language,
            self.context.target_language,
            (TermScope.PROJECT, TermScope.CLIENT, TermScope.GLOBAL),
        )
        term_ids = tuple(sorted(match.term.term_id for match in matches))
        return TerminologyResolution(matches, conflicts, terminology_fingerprint(matches), term_ids)


def _entry_from_row(row) -> TermEntry:
    return TermEntry(
        row["term_id"],
        row["source_language"],
        row["target_language"],
        row["source_term"],
        row["approved_target"],
        TermScope(row["scope"]),
        row["domain"],
        row["case_policy"],
        row["match_policy"],
        TermStatus(row["status"]),
        row["notes"],
        row["revision"],
        row["scope_id"],
    )


def _scope_applies(entry: TermEntry, context: TerminologyContext) -> bool:
    if entry.scope is TermScope.GLOBAL:
        return True
    if entry.scope is TermScope.PROJECT:
        return context.project_id is not None and entry.scope_id == context.project_id
    return context.client_id is not None and entry.scope_id == context.client_id


def _contains(source: str, entry: TermEntry) -> bool:
    return normalize_for_match(entry.source_term, entry.case_policy) in normalize_for_match(
        source, entry.case_policy
    )


def _validate_entry(entry: TermEntry) -> None:
    if not entry.term_id or not entry.source_term:
        raise ValueError("term ID and source term are required")
    if not entry.source_language or not entry.target_language:
        raise ValueError("language pair is required")
    if entry.status is TermStatus.APPROVED and not entry.approved_target:
        raise ValueError("approved target is required")
    if entry.scope is not TermScope.GLOBAL and not entry.scope_id:
        raise ValueError("project/client term requires scope_id")
    if entry.case_policy not in CASE_POLICIES or entry.match_policy not in MATCH_POLICIES:
        raise ValueError("invalid term matching policy")


XLSX_COLUMNS = (
    "term_id",
    "source_term",
    "target_term",
    "source_language",
    "target_language",
    "scope",
    "scope_id",
    "domain",
    "status",
    "case_policy",
    "match_policy",
    "notes",
)
CUSTOMER_XLSX_COLUMNS = (
    "source_term",
    "target_term",
    "source_language",
    "target_language",
    "status",
    "context",
    "notes",
    "source",
)
CASE_POLICIES = frozenset({"INSENSITIVE", "SENSITIVE"})
MATCH_POLICIES = frozenset({"EXACT"})


def import_xlsx(path: Path) -> tuple[tuple[TermEntry, ...], tuple[str, ...]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    rows = workbook.active.iter_rows(values_only=True)
    headers = tuple(str(value or "").strip() for value in next(rows, ()))
    if all(column in headers for column in XLSX_COLUMNS):
        return _import_full_xlsx_rows(headers, rows)
    if all(column in headers for column in ("source_term", "target_language")):
        return _import_customer_xlsx_rows(headers, rows)
    missing = [column for column in XLSX_COLUMNS if column not in headers]
    return (), tuple(f"TERM-XLSX-001 missing column {column}" for column in missing)


def _import_full_xlsx_rows(
    headers: tuple[str, ...], rows
) -> tuple[tuple[TermEntry, ...], tuple[str, ...]]:
    entries, findings, seen = [], [], set()
    for number, row in enumerate(rows, 2):
        data = dict(zip(headers, row, strict=False))
        try:
            term_id = str(data["term_id"] or "").strip()
            if not term_id or term_id in seen or not str(data["source_term"] or "").strip():
                raise ValueError("duplicate/empty term ID or source")
            status, scope = (
                TermStatus(str(data["status"] or "")),
                TermScope(str(data["scope"] or "")),
            )
            target = str(data["target_term"] or "").strip()
            if status is TermStatus.APPROVED and not target:
                raise ValueError("approved target required")
            entry = TermEntry(
                term_id,
                str(data["source_language"] or ""),
                str(data["target_language"] or ""),
                str(data["source_term"]).strip(),
                target,
                scope,
                str(data["domain"] or "") or None,
                str(data["case_policy"] or "INSENSITIVE"),
                str(data["match_policy"] or "EXACT"),
                status,
                str(data["notes"] or ""),
                1,
                str(data["scope_id"] or "") or None,
            )
            if not entry.source_language or not entry.target_language:
                raise ValueError("language pair required")
            if entry.case_policy not in CASE_POLICIES:
                raise ValueError("invalid case policy")
            if entry.match_policy not in MATCH_POLICIES:
                raise ValueError("invalid match policy")
            entries.append(entry)
            seen.add(term_id)
        except (TypeError, ValueError) as exc:
            findings.append(f"TERM-XLSX-002 row {number}: {exc}")
    return tuple(entries), tuple(findings)


def _import_customer_xlsx_rows(
    headers: tuple[str, ...], rows
) -> tuple[tuple[TermEntry, ...], tuple[str, ...]]:
    entries, findings = [], []
    for number, row in enumerate(rows, 2):
        data = dict(zip(headers, row, strict=False))
        source_term = str(data.get("source_term") or "").strip()
        target_language = str(data.get("target_language") or "").strip()
        source_language = str(data.get("source_language") or "").strip()
        target_term = str(data.get("target_term") or "").strip()
        if not source_term and not target_term and not target_language:
            continue
        try:
            if not source_term:
                raise ValueError("source_term required")
            if not source_language:
                raise ValueError("source_language required")
            if not target_language:
                raise ValueError("target_language required")
            raw_status = str(data.get("status") or "").strip()
            status = (
                TermStatus(raw_status)
                if raw_status
                else TermStatus.APPROVED
                if target_term
                else TermStatus.CANDIDATE
            )
            if status is TermStatus.APPROVED and not target_term:
                raise ValueError("approved target required")
            notes = str(data.get("notes") or "").strip()
            context = str(data.get("context") or "").strip()
            source = str(data.get("source") or "").strip()
            extras = []
            if context:
                extras.append(f"Context: {context}")
            if source:
                extras.append(f"Source: {source}")
            merged_notes = "\n".join(part for part in (notes, *extras) if part)
            entries.append(
                TermEntry(
                    f"USER-{number:04d}",
                    source_language,
                    target_language,
                    source_term,
                    target_term,
                    TermScope.GLOBAL,
                    status=status,
                    notes=merged_notes,
                )
            )
        except (TypeError, ValueError) as exc:
            findings.append(f"TERM-XLSX-002 row {number}: {exc}")
    return tuple(entries), tuple(findings)


def persist_xlsx_import(
    repository: SQLiteTermRepository, path: Path
) -> tuple[tuple[TermEntry, ...], tuple[str, ...]]:
    """Validate the complete workbook before the repository opens one import transaction."""
    entries, findings = import_xlsx(path)
    if findings:
        return entries, findings
    conflicts = _entry_conflicts(entries)
    if conflicts:
        return entries, tuple(
            f"TERM-XLSX-003 conflicting approved term {value}" for value in conflicts
        )
    repository.save_all(entries)
    return entries, ()


def export_xlsx(path: Path, entries: tuple[TermEntry, ...]) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "TermBase"
    sheet.append(XLSX_COLUMNS)
    for entry in sorted(entries, key=lambda value: value.term_id):
        sheet.append(
            (
                entry.term_id,
                entry.source_term,
                entry.approved_target,
                entry.source_language,
                entry.target_language,
                entry.scope,
                entry.scope_id or "",
                entry.domain or "",
                entry.status,
                entry.case_policy,
                entry.match_policy,
                entry.notes,
            )
        )
    workbook.save(path)


def export_customer_template_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Customer Glossary"
    sheet.append(CUSTOMER_XLSX_COLUMNS)
    sheet.append(
        (
            "ОКУ",
            "ECL",
            "ru",
            "en",
            "APPROVED",
            "IFRS 9 / банковская отчётность",
            "Если термин утверждён у клиента, оставьте статус APPROVED.",
            "customer glossary",
        )
    )
    instructions = workbook.create_sheet("Instructions")
    instructions.append(("Поле", "Правило"))
    instructions.append(("source_term", "Обязательное поле. Термин на языке исходника."))
    instructions.append(("target_term", "Оставьте пустым, если нужен подбор/проверка перевода."))
    instructions.append(("source_language", "Код языка исходника, например ru или de."))
    instructions.append(("target_language", "Код целевого языка, например en, fr, de."))
    instructions.append(("status", "APPROVED или CANDIDATE. Пусто = APPROVED, если target_term заполнен."))
    instructions.append(("context", "Короткий контекст, если без него термин неоднозначен."))
    instructions.append(("notes", "Комментарий клиента или уточнение по употреблению."))
    instructions.append(("source", "Источник термина: glossary, style guide, previous translation и т.п."))
    workbook.save(path)


def _entry_conflicts(entries: tuple[TermEntry, ...]) -> tuple[str, ...]:
    grouped: dict[tuple[str, str, str, TermScope, str | None, str | None], set[str]] = {}
    for entry in entries:
        if entry.status is not TermStatus.APPROVED:
            continue
        key = (
            entry.source_language,
            entry.target_language,
            normalize_for_match(entry.source_term, entry.case_policy),
            entry.scope,
            entry.scope_id,
            entry.domain,
        )
        grouped.setdefault(key, set()).add(entry.approved_target)
    return tuple(sorted(key[2] for key, targets in grouped.items() if len(targets) > 1))
