from __future__ import annotations

from pathlib import Path

import pytest

from translink.core.errors import RouteExhausted
from translink.core.models import TextToken
from translink.providers import MockProvider, ModelRouter
from translink.providers.contract import Route
from translink.terminology import SQLiteTermRepository, TermEntry, TermScope, TermStatus
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.translation.production_qa import (
    Severity,
    protect_literal_tokens,
    restore_literal_tokens,
)
from translink.workflows import MQXLIFFProviderJobWorkflow


def _source(path: Path, texts: tuple[str, ...]) -> Path:
    units = "".join(
        f'<trans-unit id="u{i}" mq:segmentguid="g{i}"><source>{text}</source>'
        f"<target>{text}</target></trans-unit>"
        for i, text in enumerate(texts)
    )
    path.write_text(
        '<?xml version="1.0"?><xliff version="1.2" '
        'xmlns="urn:oasis:names:tc:xliff:document:1.2" xmlns:mq="MQXliff">'
        '<file source-language="ru" target-language="en" datatype="x-memoq"><body>'
        + units
        + "</body></file></xliff>",
        encoding="utf-8",
    )
    return path


def _workflow(root: Path, provider: MockProvider) -> MQXLIFFProviderJobWorkflow:
    return MQXLIFFProviderJobWorkflow(
        root,
        ModelRouter(
            {
                "bulk_translation": Route("bulk_translation", "bulk-v1", provider),
                "hard_retry": Route("hard_retry", "hard-v1", provider),
            }
        ),
        BatchPlanner(BatchPlannerConfig(max_units=20)),
    )


def _term(
    term_id: str,
    source: str,
    target: str,
    scope: TermScope,
    scope_id: str | None = None,
    status: TermStatus = TermStatus.APPROVED,
) -> TermEntry:
    return TermEntry(
        term_id,
        "ru",
        "en",
        source,
        target,
        scope,
        status=status,
        scope_id=scope_id,
    )


def _target_text(workflow, job_id: str, order: int) -> str:
    result = workflow.store.latest_result(workflow.store.units(job_id)[order].unit_id)
    assert result is not None
    return "".join(token.text for token in result.tokens if isinstance(token, TextToken))


def test_literal_marker_validation_covers_missing_invented_duplicate_changed_and_malformed() -> (
    None
):
    masked, literals = protect_literal_tokens((TextToken("ОРНЗ 22006014805"),))
    assert masked == (TextToken("[[TL_LITERAL:1]]"),)
    cases = (
        "",
        "[[TL_LITERAL:1]] [[TL_LITERAL:999]]",
        "[[TL_LITERAL:1]] [[TL_LITERAL:1]]",
        "[[TL_LITERAL:77]]",
        "[[TL_LITERAL:x]]",
    )
    for value in cases:
        _, findings = restore_literal_tokens((TextToken(value),), literals)
        assert findings
        assert all(finding.severity is Severity.BLOCKING for finding in findings)


def test_complete_persisted_happy_path_masks_literals_and_bypasses_pass_through(tmp_path) -> None:
    provider = MockProvider("term_obey")
    workflow = _workflow(tmp_path / "runtime", provider)
    SQLiteTermRepository(workflow.store).save_all(
        (
            _term("ifrs", "МСФО", "IFRS", TermScope.GLOBAL),
            _term("bank", "Банк", "Bank", TermScope.CLIENT, "client-A"),
            _term("ecl", "ОКУ", "ECL", TermScope.PROJECT, "project-A"),
            _term(
                "candidate",
                "резерв",
                "provision",
                TermScope.PROJECT,
                "project-A",
                TermStatus.CANDIDATE,
            ),
        )
    )
    source = _source(
        tmp_path / "source.mqxliff",
        (
            "ОКУ применяется.",
            "Банк отчитывается.",
            "МСФО применяется.",
            "Регистратор ОРНЗ 22006014805 действует.",
            "-",
            "12 994 215",
            "Обычный текст.",
        ),
    )
    job_id = workflow.create_job(
        workflow.register_source(source), project_id="project-A", client_id="client-A"
    )
    assert workflow.render_and_validate_batched_job(job_id).state == "COMPLETED"
    assert len(provider.invocations) == 1
    request = provider.requests[0]
    assert len(request.segments) == 5
    assert {term.term_id for term in request.required_terms} == {"ifrs", "bank", "ecl"}
    literal_segment = next(
        segment for segment in request.segments if "TL_LITERAL" in str(segment.source_tokens)
    )
    assert "22006014805" not in str(literal_segment.source_tokens)
    assert "22006014805" not in str(literal_segment.seed_tokens)
    assert "[[TL_LITERAL:1]]" in str(literal_segment.source_tokens)
    assert "ОРНЗ 22006014805" in _target_text(workflow, job_id, 3)
    assert _target_text(workflow, job_id, 4) == "-"
    assert _target_text(workflow, job_id, 5) == "12 994 215"
    assert len(workflow.store.usage(job_id)) == 1
    assert workflow.store.usage(job_id)[0]["input_units"] == 5
    assert not workflow.store.qa_findings(job_id)
    workflow.close()

    restarted = _workflow(tmp_path / "runtime", provider)
    assert restarted.process_batched_job(job_id) == 0
    assert len(provider.invocations) == 1
    assert restarted.store.get_job(job_id).state == "COMPLETED"
    restarted.close()


@pytest.mark.parametrize(
    ("mode", "expected_code"),
    [
        ("literal_removed", "LIT-001 PROTECTED_LITERAL"),
        ("literal_invented", "LIT-002 INVENTED_LITERAL"),
    ],
)
def test_literal_failure_is_persisted_and_requires_review(tmp_path, mode, expected_code) -> None:
    provider = MockProvider(mode)
    workflow = _workflow(tmp_path / "runtime", provider)
    source = _source(tmp_path / "source.mqxliff", ("ОРНЗ 22006014805 действует.",))
    job_id = workflow.create_job(workflow.register_source(source))
    with pytest.raises(RouteExhausted, match="requires review"):
        workflow.process_batched_job(job_id)
    assert workflow.store.get_job(job_id).state == "REVIEW_REQUIRED"
    assert expected_code in {finding["code"] for finding in workflow.store.qa_findings(job_id)}
    assert [attempt["state"] for attempt in workflow.store.batch_attempts(job_id)] == [
        "QA_REJECTED",
        "QA_REJECTED",
    ]
    assert len(workflow.store.usage(job_id)) == 2
    assert workflow.store.latest_result(workflow.store.units(job_id)[0].unit_id) is None
    workflow.close()

    restarted = _workflow(tmp_path / "runtime", provider)
    with pytest.raises(RouteExhausted, match="requires review"):
        restarted.process_batched_job(job_id)
    assert len(provider.invocations) == 2
    restarted.close()


def test_mandatory_term_violation_is_qa_rejected_not_accepted(tmp_path) -> None:
    provider = MockProvider("term_violation")
    workflow = _workflow(tmp_path / "runtime", provider)
    SQLiteTermRepository(workflow.store).save_all(
        (_term("ecl", "ОКУ", "ECL", TermScope.PROJECT, "project-A"),)
    )
    source = _source(tmp_path / "source.mqxliff", ("ОКУ применяется.",))
    job_id = workflow.create_job(workflow.register_source(source), project_id="project-A")
    with pytest.raises(RouteExhausted, match="requires review"):
        workflow.process_batched_job(job_id)
    findings = workflow.store.qa_findings(job_id)
    assert {finding["code"] for finding in findings} == {"TERM-001 REQUIRED_MISSING"}
    assert workflow.store.get_job(job_id).state == "REVIEW_REQUIRED"
    assert workflow.store.latest_result(workflow.store.units(job_id)[0].unit_id) is None
    assert len(workflow.store.usage(job_id)) == 2
    workflow.close()


def test_numeric_locale_passes_but_mutation_requires_review(tmp_path) -> None:
    valid_provider = MockProvider("numeric_locale")
    valid = _workflow(tmp_path / "valid-runtime", valid_provider)
    source = _source(tmp_path / "valid.mqxliff", ("Сумма 15 709 рублей.",))
    valid_job = valid.create_job(valid.register_source(source))
    assert valid.render_and_validate_batched_job(valid_job).state == "COMPLETED"
    assert "15,709" in _target_text(valid, valid_job, 0)
    valid.close()

    invalid_provider = MockProvider("numeric_mutated")
    invalid = _workflow(tmp_path / "invalid-runtime", invalid_provider)
    source = _source(tmp_path / "invalid.mqxliff", ("Сумма 15 709 рублей.",))
    invalid_job = invalid.create_job(invalid.register_source(source))
    with pytest.raises(RouteExhausted, match="requires review"):
        invalid.process_batched_job(invalid_job)
    assert "NUM-001 VALUE_MISSING" in {
        finding["code"] for finding in invalid.store.qa_findings(invalid_job)
    }
    assert invalid.store.get_job(invalid_job).state == "REVIEW_REQUIRED"
    invalid.close()
