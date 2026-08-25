"""Small three-mode operator workspace around the existing translation engine.

This module intentionally contains routing, inspection and portable-pack plumbing
only.  Translation remains owned by the established MVP/workflow services.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook

from translink.mvp.documents import detect_adapter

ROOT_RULES = "TRANSLINK_RULES.md"
REPO_ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = REPO_ROOT / ROOT_RULES
FALLBACK_PACK_RULES = """# Translink translation rules

## Purpose
Produce an accurate professional translation while preserving meaning, structure,
numbers, identifiers, approved terminology and all source content.

## Source priority
1. Explicit user instructions; 2. supplied glossary; 3. applicable approved
terminology; 4. supplied reference translations; 5. official customer material;
6. official customer website; 7. regulator, standard or manufacturer sources.

## Terminology
Approved terms are mandatory. New or uncertain terms are CANDIDATE only. Do not
silently replace approved wording. Produce or update `job_glossary.xlsx` and put
unresolved questions in `review_notes.md`.

## Protected content
Never change semantic numeric values, dates, legal identifiers, registration
numbers or protected placeholders. Locale punctuation may change only when the
value remains equivalent. Never invent identifiers.

## Research
Use only verified official primary sources when research is explicitly requested.
If that cannot be enforced, do not browse; leave the term as CANDIDATE.

## Format and output
Preserve structure and formatting where technically possible. Never overwrite
the originals. Return translated documents, `job_glossary.xlsx`, and, when
needed, `review_notes.md`. Do not claim perfect binary/layout preservation when
the format does not support it.

## Final checks
Check terminology, numbers, dates, identifiers, omitted content, output
structure and unresolved questions before finalizing.
"""


def load_rules_text() -> str:
    try:
        return RULES_PATH.read_text(encoding="utf-8")
    except OSError:
        return FALLBACK_PACK_RULES


@dataclass(frozen=True, slots=True)
class FileRecord:
    filename: str
    role: str
    format: str
    size: int
    sha256: str
    text_tokens: int
    units: int | None
    ocr_required: bool
    confidence: str


@dataclass(frozen=True, slots=True)
class RouteDecision:
    mode: str
    estimated_total_context: int
    reason: str
    source_tokens: int
    reference_tokens: int
    rules_tokens: int
    glossary_tokens: int
    template_text_tokens: int


@dataclass(frozen=True, slots=True)
class RoutingLimits:
    direct_context_tokens: int = 30_000
    direct_max_files: int = 8
    direct_max_units: int = 600
    direct_max_bytes: int = 50_000_000


class JobRouter:
    """Public routing boundary shared by CLI and future UI callers."""

    def __init__(self, limits: RoutingLimits | None = None) -> None:
        self.limits = limits or RoutingLimits()

    def route(self, input_dir: Path, mode: str | None = None) -> RouteDecision:
        return route_records(inspect_files(input_dir), limits=self.limits, mode=mode)


class OfficialSourcePolicy:
    """Offline guard for research records; it never performs web requests."""

    def __init__(self, official_domains: tuple[str, ...] = ()) -> None:
        self.official_domains = tuple(
            domain.casefold().removeprefix("www.") for domain in official_domains
        )

    def allows(self, url: str) -> bool:
        from urllib.parse import urlparse

        host = urlparse(url).hostname
        if not host or urlparse(url).scheme not in {"https"}:
            return False
        host = host.casefold().removeprefix("www.")
        return any(
            host == domain or host.endswith("." + domain) for domain in self.official_domains
        )


def estimate_tokens(text: str) -> int:
    """Conservative, dependency-free estimate used for routing only."""
    return max(1, (len(text) + 3) // 4) if text else 0


def _role(path: Path) -> tuple[str, str]:
    name = path.name.casefold()
    parts = tuple(part.casefold() for part in path.parts[:-1])
    suffix = path.suffix.casefold().lstrip(".") or "unknown"
    if any(word in part for part in parts for word in ("переписк", "correspond", "email", "mail")):
        return "SUPPORTING_REFERENCE", "high"
    if any(word in part for part in parts for word in ("заявк", "request", "brief")):
        return "SUPPORTING_REFERENCE", "high"
    if any(word in part for part in parts for word in ("верстк", "layout", "dtp")):
        return "TEMPLATE", "high"
    if suffix == "mqxliff" and any(
        word in part for part in parts for word in ("memoq", "trados", "smartcat", "окк")
    ):
        return "SOURCE", "high"
    if any(word in part for part in parts for word in ("memoq", "trados", "smartcat", "окк")):
        return "SUPPORTING_REFERENCE", "medium"
    if any(word in part for part in parts for word in ("перевод", "reference", "references", "ref")):
        return "REFERENCE_TRANSLATION", "high"
    if any(word in part for part in parts for word in ("исходник", "source")):
        return "SOURCE", "high"
    if any(word in part for part in parts for word in ("шаблон", "template")):
        return "TEMPLATE", "high"
    if any(word in part for part in parts for word in ("глосс", "gloss", "termbase", "термин")):
        return "GLOSSARY", "high"
    if "gloss" in name or "термин" in name or "глосс" in name:
        return "GLOSSARY", "high"
    if any(word in name for word in ("reference", "previous", "old", "перевод", "референс")):
        return "REFERENCE_TRANSLATION", "medium"
    if any(word in name for word in ("template", "шаблон")):
        return "TEMPLATE", "high"
    if any(word in name for word in ("style", "guide", "стиль")):
        return "STYLE_GUIDE", "medium"
    if suffix in {"docx", "mqxliff", "txt", "csv", "xlsx", "pdf"}:
        return "SOURCE", "medium"
    return "UNKNOWN", "low"


def inspect_files(input_dir: Path) -> tuple[FileRecord, ...]:
    records: list[FileRecord] = []
    paths = [p for p in input_dir.rglob("*") if p.is_file()]
    for path in sorted(paths, key=lambda p: str(p.relative_to(input_dir)).casefold()):
        relative_path = path.relative_to(input_dir)
        digest = sha256(path.read_bytes()).hexdigest()
        role, confidence = _role(path)
        tokens = 0
        units: int | None = None
        ocr = False
        try:
            if path.suffix.casefold() == ".mqxliff":
                from translink.adapters.mqxliff import MQXLIFFAdapter

                document = MQXLIFFAdapter().extract_path(path)
                units = len(document.units)
                tokens = sum(
                    estimate_tokens("".join(t.text for t in unit.source_tokens))
                    for unit in document.units
                )
            else:
                document = detect_adapter(path)
                extracted = document.extract(path)
                units = len(extracted.units)
                tokens = sum(estimate_tokens(unit.source) for unit in extracted.units)
                ocr = path.suffix.casefold() == ".pdf" and not extracted.units
        except Exception:
            if path.suffix.casefold() in {".txt", ".csv", ".md"}:
                tokens = estimate_tokens(path.read_text(encoding="utf-8", errors="ignore"))
            elif path.suffix.casefold() == ".pdf":
                ocr = True
                tokens = estimate_tokens(path.read_bytes().decode("latin1", errors="ignore"))
            elif path.suffix.casefold() == ".mqxliff":
                tokens = estimate_tokens(path.read_bytes().decode("utf-8", errors="ignore"))
        records.append(
            FileRecord(
                relative_path.as_posix(),
                role,
                suffix_or_unknown(path),
                path.stat().st_size,
                digest,
                tokens,
                units,
                ocr,
                confidence,
            )
        )
    return tuple(records)


def suffix_or_unknown(path: Path) -> str:
    return path.suffix.casefold().lstrip(".") or "unknown"


def route_records(
    records: tuple[FileRecord, ...], *, limits: RoutingLimits | None = None, mode: str | None = None
) -> RouteDecision:
    limits = limits or RoutingLimits()
    source = sum(item.text_tokens for item in records if item.role == "SOURCE")
    reference = sum(item.text_tokens for item in records if item.role == "REFERENCE_TRANSLATION")
    glossary = sum(item.text_tokens for item in records if item.role == "GLOSSARY")
    template = sum(item.text_tokens for item in records if item.role == "TEMPLATE")
    rules = estimate_tokens(load_rules_text())
    total = source + reference + glossary + template + rules
    units = sum(item.units or 0 for item in records if item.role == "SOURCE")
    reasons: list[str] = []
    if not records:
        return RouteDecision(
            "CHAT",
            total,
            "Нет документов: это обсуждение, а не выполнение.",
            source,
            reference,
            rules,
            glossary,
            template,
        )
    if any(item.ocr_required for item in records):
        reasons.append("требуется OCR")
    if any(item.role == "SOURCE" and item.format == "mqxliff" for item in records):
        reasons.append("MQXLIFF требует детерминированного CAT workflow")
    if units > limits.direct_max_units:
        reasons.append(f"{units} CAT units превышают лимит Direct")
    if total > limits.direct_context_tokens:
        reasons.append(f"оценка контекста {total:,} токенов превышает безопасный лимит")
    if len(records) > limits.direct_max_files:
        reasons.append(f"{len(records)} файлов превышают лимит Direct")
    if sum(item.size for item in records) > limits.direct_max_bytes:
        reasons.append("объём файлов превышает безопасный лимит")
    recommended = "CODEX_AGENT" if reasons else "DIRECT_LLM"
    if mode:
        normalized = {"chat": "CHAT", "direct": "DIRECT_LLM", "agent": "CODEX_AGENT"}.get(
            mode.casefold(), mode.upper()
        )
        if normalized == "DIRECT_LLM" and reasons:
            reasons.append("внимание: выбран Direct вручную, хотя он небезопасен")
        recommended = normalized
    reason = (
        "; ".join(reasons)
        if reasons
        else "Файлы и извлечённый текст помещаются в консервативный Direct-контекст"
    )
    return RouteDecision(recommended, total, reason, source, reference, rules, glossary, template)


def create_job(root: Path, job_id: str) -> Path:
    job = root / "jobs" / job_id
    for name in ("input", "references", "templates", "work", "output"):
        (job / name).mkdir(parents=True, exist_ok=True)
    (job / "task_spec.json").write_text(
        json.dumps(
            {
                "job_id": job_id,
                "mode": None,
                "instructions": "",
                "source_language": "ru",
                "target_language": "en",
                "target_languages": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return job


def inspect_job(job: Path) -> dict[str, object]:
    records: list[FileRecord] = []
    for directory_name in ("input", "references", "templates"):
        directory = job / directory_name
        if not directory.is_dir():
            continue
        prefix = "" if directory_name == "input" else directory_name + "/"
        records.extend(
            FileRecord(
                prefix + record.filename,
                (
                    "TEMPLATE"
                    if directory_name == "templates"
                    else "REFERENCE_TRANSLATION"
                    if directory_name == "references" and record.role == "SOURCE"
                    else record.role
                ),
                record.format,
                record.size,
                record.sha256,
                record.text_tokens,
                record.units,
                record.ocr_required,
                record.confidence,
            )
            for record in inspect_files(directory)
        )
    records_tuple = tuple(records)
    decision = route_records(records_tuple)
    payload = {
        "job_id": job.name,
        "created_at": datetime.now(UTC).isoformat(),
        "files": [asdict(record) for record in records_tuple],
        "route": asdict(decision),
    }
    (job / "job_manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload


def build_pack(job: Path) -> Path:
    manifest = inspect_job(job)
    pack = job / "llm_pack"
    if pack.exists():
        shutil.rmtree(pack)
    pack.mkdir(parents=True)
    (pack / ROOT_RULES).write_text(load_rules_text(), encoding="utf-8")
    task = json.loads((job / "task_spec.json").read_text(encoding="utf-8"))
    sources = [item for item in manifest["files"] if item["role"] != "UNKNOWN"]
    lines = ["# Translation Job", "", f"Job: {job.name}", "", "Files:"]
    for item in sources:
        lines.append(f"- {item['filename']} ({item['role']})")
        source_path = job / item["filename"]
        if not source_path.exists():
            source_path = job / "input" / item["filename"]
        destination = pack / item["filename"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, destination)
    lines.extend(
        [
            "",
            "Instructions:",
            task.get("instructions") or "Translate according to TRANSLINK_RULES.md.",
            "",
            "Output:",
            "translated document(s), job_glossary.xlsx, and review_notes.md when needed.",
        ]
    )
    (pack / "JOB.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    pack_manifest = {
        "job_id": job.name,
        "portable": True,
        "rules": ROOT_RULES,
        "files": sources,
        "route": manifest["route"],
    }
    (pack / "PACK_MANIFEST.json").write_text(
        json.dumps(pack_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return pack


def _job_path(root: Path, job_id: str) -> Path:
    path = root / "jobs" / job_id
    if not path.is_dir():
        raise SystemExit(f"Задача не найдена: {job_id}")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m translink.agent")
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="каталог рабочего пространства"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new")
    new.add_argument("job")
    for command in ("inspect", "glossary", "pack", "status", "run"):
        sub.add_parser(command).add_argument("job")
    route_parser = sub.add_parser("route")
    route_parser.add_argument("job")
    route_parser.add_argument("--mode", choices=("chat", "direct", "agent"))
    args = parser.parse_args(argv)
    root = args.root
    if args.command == "new":
        job = create_job(root, args.job)
        print(f"Создана задача: {job}")
        return 0
    job = _job_path(root, args.job)
    if args.command in {"inspect", "route", "pack", "glossary"}:
        manifest = inspect_job(job)
        if args.command == "pack":
            print(f"Portable pack: {build_pack(job)}")
        elif args.command == "glossary":
            print(
                "Job Glossary формируется существующим translation workflow после создания persisted job."
            )
        elif args.command == "route":
            route = asdict(route_records(inspect_files(job / "input"), mode=args.mode))
            print(
                f"Recommended mode: {route['mode']}\nReason: {route['reason']}\nEstimated context: {route['estimated_total_context']:,} tokens"
            )
        else:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0
    if args.command == "status":
        manifest = job / "job_manifest.json"
        print(
            manifest.read_text(encoding="utf-8")
            if manifest.exists()
            else "Сначала выполните inspect"
        )
        return 0
    if args.command == "run":
        return _run_existing_engine(job)
    return 0


def _run_existing_engine(job: Path) -> int:
    """Execute one explicit Agent job through the established MVP workflow."""
    from translink.job_glossary import JOB_GLOSSARY_COLUMNS, JobGlossaryRepository
    from translink.mvp.service import MvpJobService
    from translink.mvp.tasks import InterpretedTask
    from translink.mvp.workspace import MvpWorkspace
    from translink.providers import ModelRouter, ProxyAPIConfig, ProxyAPIProvider, Route

    config = ProxyAPIConfig.from_environment()
    if config is None:
        print("Нужен PROXYAPI_API_KEY; перевод не запускался.", file=sys.stderr)
        return 2
    manifest = inspect_job(job)
    source_records = [item for item in manifest["files"] if item["role"] == "SOURCE"]
    if not source_records:
        print("Не найден SOURCE-файл в input/.", file=sys.stderr)
        return 2
    multi_source = len(source_records) > 1
    glossary_record = next(
        (item for item in manifest["files"] if item["role"] == "GLOSSARY"), None
    )
    template_records = [item for item in manifest["files"] if item["role"] == "TEMPLATE"]
    if len(template_records) > 1:
        print(
            "Найдено несколько TEMPLATE-файлов. Для автоматического run поддерживается не более одного шаблона.",
            file=sys.stderr,
        )
        return 2
    template_record = template_records[0] if template_records else None
    task_path = job / "task_spec.json"
    task_data = json.loads(task_path.read_text(encoding="utf-8")) if task_path.exists() else {}
    target_languages = _target_languages(task_data)
    source_language = task_data.get("source_language", "ru")
    workspace = MvpWorkspace.initialize(job)
    service = MvpJobService(
        workspace,
        ModelRouter(
            {
                "bulk_translation": Route(
                    "bulk_translation", config.route_revision, ProxyAPIProvider(config)
                )
            }
        ),
    )
    runs: list[dict[str, str]] = []
    glossary_exports: list[tuple[str, str, bytes]] = []
    review_notes: list[str] = []
    try:
        glossary_path = _job_material_path(job, glossary_record["filename"]) if glossary_record else None
        template_path = _job_material_path(job, template_record["filename"]) if template_record else None
        for source_record in source_records:
            source_path = _job_material_path(job, source_record["filename"])
            for target_language in target_languages:
                task = InterpretedTask(
                    "translation",
                    (source_record["filename"],),
                    source_language,
                    target_language,
                    (glossary_record["filename"],) if glossary_record else (),
                    template_record["filename"] if template_record else None,
                    Path(source_record["filename"]).suffix.lstrip(".") or "docx",
                    "same_format",
                    task_data.get("instructions", "Translate according to JOB.md."),
                )
                job_id = service.create_job(
                    task,
                    source_path,
                    glossary=glossary_path,
                    template=template_path,
                    export_job_glossary=not multi_source,
                )
                status = service.run(job_id)
                runs.append(
                    {
                        "job_id": job_id,
                        "source": source_record["filename"],
                        "target_language": target_language,
                        "state": status.state,
                        "output": status.output_filename or "",
                    }
                )
                artifact_id = JobGlossaryRepository(service.store).artifact_id(job_id)
                if artifact_id is not None:
                    artifact = service.store.get_artifact(artifact_id)
                    glossary_exports.append(
                        (
                            target_language,
                            source_record["filename"],
                            Path(artifact.storage_path).read_bytes(),
                        )
                    )
                if status.state != "COMPLETED":
                    review_notes.append(
                        f"- {source_record['filename']} -> {target_language}: {status.state}"
                    )
        if glossary_exports:
            _merge_glossary_exports(
                glossary_exports,
                workspace.output / "job_glossary.xlsx",
                JOB_GLOSSARY_COLUMNS,
            )
            if multi_source:
                _remove_intermediate_glossaries(workspace.output, source_records)
        if review_notes:
            (workspace.output / "review_notes.md").write_text(
                "# Review Notes\n\n" + "\n".join(review_notes) + "\n",
                encoding="utf-8",
            )
        task_data["translation_job_ids"] = [item["job_id"] for item in runs]
        if runs:
            task_data["translation_job_id"] = runs[-1]["job_id"]
            task_data["target_languages"] = target_languages
        task_path.write_text(json.dumps(task_data, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = "; ".join(
            f"{item['source']} -> {item['target_language']}: {item['state']}"
            for item in runs
        )
        print(f"Job {job.name}: {summary}")
        return 0 if all(item["state"] == "COMPLETED" for item in runs) else 1
    finally:
        service.close()


def _job_material_path(job: Path, filename: str) -> Path:
    direct = job / filename
    if direct.exists():
        return direct
    for directory in ("input", "references", "templates"):
        candidate = job / directory / filename
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Не найден файл задачи: {filename}")


def _target_languages(task_data: dict[str, object]) -> list[str]:
    raw = task_data.get("target_languages")
    if isinstance(raw, str):
        values = [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]
        if values:
            return values
    if isinstance(raw, list):
        values = [str(item).strip() for item in raw if str(item).strip()]
        if values:
            return values
    fallback = str(task_data.get("target_language", "en")).strip()
    return [fallback or "en"]


def _remove_intermediate_glossaries(output_dir: Path, source_records: list[dict[str, object]]) -> None:
    stems = {Path(str(record["filename"])).stem for record in source_records}
    for stem in stems:
        candidate = output_dir / f"{stem}_job_glossary.xlsx"
        if candidate.exists():
            candidate.unlink()


def _merge_glossary_exports(
    exports: list[tuple[str, str, bytes]],
    destination: Path,
    columns: tuple[str, ...],
) -> None:
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Job Glossary"
    summary.append(columns)
    language_rows: dict[str, list[tuple[object, ...]]] = {}
    review_rows: list[tuple[str, str, str, str, str]] = []
    for target_language, source_file, payload in exports:
        glossary = load_workbook(BytesIO(payload), read_only=True, data_only=True)
        job_sheet = glossary["Job Glossary"] if "Job Glossary" in glossary.sheetnames else glossary.active
        rows = list(job_sheet.iter_rows(values_only=True))
        data_rows = rows[1:] if rows else []
        for row in data_rows:
            summary.append(row)
        language_rows.setdefault(target_language, []).extend(data_rows)
        if "Review Findings" in glossary.sheetnames:
            findings = glossary["Review Findings"]
            for row in list(findings.iter_rows(values_only=True))[1:]:
                review_rows.append(
                    (
                        target_language,
                        source_file,
                        str(row[0] or ""),
                        str(row[1] or ""),
                        str(row[2] or ""),
                    )
                )
    for language, rows in sorted(language_rows.items()):
        sheet = workbook.create_sheet(f"Glossary {language.upper()}"[:31])
        sheet.append(columns)
        for row in rows:
            sheet.append(row)
    review = workbook.create_sheet("Review Findings")
    review.append(("target_language", "source_file", "code", "normalized_source", "detail"))
    for row in review_rows:
        review.append(row)
    workbook.save(destination)


if __name__ == "__main__":
    raise SystemExit(main())
