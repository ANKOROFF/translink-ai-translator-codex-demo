from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook

from translink.agent import (
    JobRouter,
    OfficialSourcePolicy,
    _merge_glossary_exports,
    _target_languages,
    build_pack,
    create_job,
    inspect_job,
)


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
