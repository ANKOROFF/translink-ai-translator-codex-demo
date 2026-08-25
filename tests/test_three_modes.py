from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from openpyxl import Workbook, load_workbook

from translink.agent import (
    JobRouter,
    OfficialSourcePolicy,
    _merge_glossary_exports,
    _run_existing_engine,
    _target_languages,
    build_pack,
    create_job,
    inspect_job,
)
from translink.providers import MockProvider


def test_small_job_routes_direct_and_builds_portable_pack(tmp_path) -> None:
    job = create_job(tmp_path, "direct")
    (job / "input" / "report.txt").write_text("Кредитный риск\n", encoding="utf-8")
    (job / "input" / "glossary.xlsx").write_bytes(b"synthetic")

    manifest = inspect_job(job)
    assert manifest["route"]["mode"] == "DIRECT_LLM"
    pack = build_pack(job)
    assert (pack / "TRANSLINK_RULES.md").is_file()
    assert (pack / "JOB.md").is_file()
    repo_rules = (
        Path(__file__).resolve().parents[1] / "TRANSLINK_RULES.md"
    ).read_text(encoding="utf-8")
    assert (pack / "TRANSLINK_RULES.md").read_text(encoding="utf-8") == repo_rules
    payload = json.loads((pack / "PACK_MANIFEST.json").read_text(encoding="utf-8"))
    assert payload["portable"] is True
    assert (pack / "report.txt").is_file()


def test_large_cat_job_routes_agent_without_loading_full_context(tmp_path) -> None:
    job = create_job(tmp_path, "large")
    # A deterministic MQXLIFF fixture is enough to exercise the CAT route gate.
    source = tmp_path / "source.mqxliff"
    source.write_text(
        "<xliff version='1.2'><file source-language='ru' target-language='en'><body>"
        + "".join(
            f"<trans-unit id='{i}'><source>Сегмент {i}</source><target/></trans-unit>"
            for i in range(700)
        )
        + "</body></file></xliff>",
        encoding="utf-8",
    )
    (job / "input" / source.name).write_bytes(source.read_bytes())
    decision = JobRouter().route(job / "input")
    assert decision.mode == "CODEX_AGENT"
    assert decision.source_tokens > 0


def test_inspect_job_recursively_detects_roles_from_bundle_folders(tmp_path) -> None:
    job = create_job(tmp_path, "bundle-folders")
    (job / "input" / "Исходник").mkdir(parents=True)
    (job / "input" / "Перевод").mkdir(parents=True)
    (job / "input" / "Переписка").mkdir(parents=True)
    (job / "input" / "Верстка").mkdir(parents=True)
    (job / "input" / "ОКК").mkdir(parents=True)
    (job / "input" / "Исходник" / "report.txt").write_text("Кредитный риск\n", encoding="utf-8")
    (job / "input" / "Перевод" / "report_en.txt").write_text("Credit risk\n", encoding="utf-8")
    (job / "input" / "Переписка" / "notes.txt").write_text("client note\n", encoding="utf-8")
    (job / "input" / "Верстка" / "layout.docx").write_text("template", encoding="utf-8")
    (job / "input" / "ОКК" / "bilingual.mqxliff").write_text(
        "<xliff version='1.2'><file source-language='ru' target-language='en'><body></body></file></xliff>",
        encoding="utf-8",
    )
    (job / "input" / "ОКК" / "qa-note.txt").write_text("qa note\n", encoding="utf-8")

    manifest = inspect_job(job)
    roles = {item["filename"]: item["role"] for item in manifest["files"]}

    assert roles["Исходник/report.txt"] == "SOURCE"
    assert roles["Перевод/report_en.txt"] == "REFERENCE_TRANSLATION"
    assert roles["Переписка/notes.txt"] == "SUPPORTING_REFERENCE"
    assert roles["Верстка/layout.docx"] == "TEMPLATE"
    assert roles["ОКК/bilingual.mqxliff"] == "SOURCE"
    assert roles["ОКК/qa-note.txt"] == "SUPPORTING_REFERENCE"


def test_chat_is_selected_without_documents(tmp_path) -> None:
    assert JobRouter().route(tmp_path).mode == "CHAT"


def test_official_source_policy_rejects_unofficial_and_http_sources() -> None:
    policy = OfficialSourcePolicy(("regulator.example",))
    assert policy.allows("https://regulator.example/manual")
    assert policy.allows("https://sub.regulator.example/manual")
    assert not policy.allows("https://blog.example/manual")
    assert not policy.allows("http://regulator.example/manual")


def test_target_languages_accepts_list_and_falls_back_to_single_target() -> None:
    assert _target_languages({"target_languages": ["en", "de"]}) == ["en", "de"]
    assert _target_languages({"target_languages": "en, de", "target_language": "fr"}) == [
        "en",
        "de",
    ]
    assert _target_languages({"target_language": "fr"}) == ["fr"]


def test_merge_glossary_exports_creates_summary_language_and_review_sheets(tmp_path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Job Glossary"
    columns = (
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
    sheet.append(columns)
    sheet.append(
        (
            "T1",
            "ОКУ",
            "ECL",
            "ru",
            "en",
            "APPROVED",
            "USER_GLOSSARY",
            "GLOBAL",
            "",
            2,
            "report.docx",
            "para-1",
            "context",
            0.9,
            "provided canonical glossary",
            "",
        )
    )
    review = workbook.create_sheet("Review Findings")
    review.append(("code", "normalized_source", "detail"))
    review.append(("JOB_TERM_SCOPE_CONFLICT", "оку", "scope mismatch"))
    buffer = BytesIO()
    workbook.save(buffer)

    destination = tmp_path / "job_glossary.xlsx"
    _merge_glossary_exports([("en", "report.docx", buffer.getvalue())], destination, columns)
    merged = load_workbook(destination, read_only=True, data_only=True)
    assert merged.sheetnames == ["Job Glossary", "Glossary EN", "Review Findings"]
    assert merged["Glossary EN"]["B2"].value == "ОКУ"
    assert merged["Review Findings"]["A2"].value == "en"


def test_run_existing_engine_translates_multiple_files_with_one_shared_glossary(
    tmp_path, monkeypatch
) -> None:
    job = create_job(tmp_path, "bundle")
    (job / "input" / "first.txt").write_text("Кредитный риск\n", encoding="utf-8")
    (job / "input" / "second.txt").write_text("ОКУ\n", encoding="utf-8")
    (job / "task_spec.json").write_text(
        json.dumps(
            {
                "job_id": "bundle",
                "instructions": "Translate according to TRANSLINK_RULES.md.",
                "source_language": "ru",
                "target_language": "en",
                "target_languages": ["en"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    provider = MockProvider("marker")
    monkeypatch.setattr(
        "translink.providers.ProxyAPIProvider",
        lambda _config: provider,
    )
    monkeypatch.setattr(
        "translink.providers.ProxyAPIConfig.from_environment",
        classmethod(lambda cls: SimpleNamespace(route_revision="mock-v1")),
    )

    assert _run_existing_engine(job) == 0

    outputs = {path.name for path in (job / "output").iterdir() if path.is_file()}
    assert "first_RU-EN_translated.txt" in outputs
    assert "second_RU-EN_translated.txt" in outputs
    assert "job_glossary.xlsx" in outputs
    assert "first_job_glossary.xlsx" not in outputs
    assert "second_job_glossary.xlsx" not in outputs

    workbook = load_workbook(job / "output" / "job_glossary.xlsx", read_only=True, data_only=True)
    assert workbook.sheetnames == ["Job Glossary", "Glossary EN", "Review Findings"]
    assert workbook["Job Glossary"].max_row > 1
