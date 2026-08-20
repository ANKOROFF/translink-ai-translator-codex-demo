from __future__ import annotations

import pytest

from translink.adapters.mqxliff import MQXLIFFAdapter
from translink.benchmark import (
    _cost_summary,
    _recommend,
    _review_rows,
    aggregate_latency_ms,
    benchmark_preflight,
    calculate_metrics,
    category_counts,
    cross_model_disagreement,
    execute_model_runs,
    numbers_preserved,
    placeholders_match_source,
    require_private_benchmark_gate,
    select_corpus,
)
from translink.core.models import (
    InlineToken,
    LanguagePair,
    SourceLocation,
    TargetRevision,
    TextToken,
    TranslationUnit,
    token_fingerprint,
)


def test_corpus_selection_is_deterministic_and_records_provenance(basic_path) -> None:
    units = MQXLIFFAdapter().extract_path(basic_path).units
    first = select_corpus(units, size=2)
    second = select_corpus(units, size=2)
    assert first == second
    assert {item.source_fingerprint for item in first} == {
        unit.source_fingerprint for unit in units
    }


def test_metrics_are_explicitly_reference_secondary() -> None:
    metrics = calculate_metrics(
        [
            {
                "target": "translated",
                "placeholder_ok": True,
                "numbers_ok": True,
                "untranslated_source": False,
                "reference_similarity": 0.5,
            },
            {
                "target": "",
                "placeholder_ok": False,
                "numbers_ok": False,
                "untranslated_source": True,
                "reference_similarity": 0.0,
            },
        ]
    )
    assert metrics["successful_segment_rate"] == 0.5
    assert metrics["mean_reference_similarity"] == 0.25


def test_private_benchmark_gate_requires_all_explicit_values(monkeypatch) -> None:
    monkeypatch.delenv("ALLOW_PRIVATE_BENCHMARK", raising=False)
    monkeypatch.delenv("PROXYAPI_API_KEY", raising=False)
    monkeypatch.delenv("BENCHMARK_MODELS", raising=False)
    with pytest.raises(RuntimeError, match="ALLOW_PRIVATE_BENCHMARK"):
        require_private_benchmark_gate()
    monkeypatch.setenv("ALLOW_PRIVATE_BENCHMARK", "1")
    monkeypatch.setenv("PROXYAPI_API_KEY", "test")
    monkeypatch.setenv("BENCHMARK_MODELS", "a,b,c,d")
    with pytest.raises(RuntimeError, match="maximum"):
        require_private_benchmark_gate()


def test_numbers_are_multiplicity_aware_and_normalize_decimal_separator() -> None:
    assert not numbers_preserved("100 and 100", "100")
    assert numbers_preserved("1,50 and 100", "1.50 and 100")
    assert not numbers_preserved("1,50", "1.51")


def test_source_is_the_placeholder_authority_not_reference_target() -> None:
    source = (TextToken("Open "), InlineToken("source-tag", "bpt", "1"))
    generated = (TextToken("Откройте "), InlineToken("source-tag", "bpt", "1"))
    reference_target = (TextToken("ignored"), InlineToken("other-tag", "ph"))
    assert placeholders_match_source(source, generated)
    assert not placeholders_match_source(source, reference_target)


def test_stratification_includes_technical_quota_when_present(basic_path) -> None:
    units = MQXLIFFAdapter().extract_path(basic_path).units
    corpus = select_corpus(units, size=10)
    counts = category_counts(corpus)
    assert set(counts) == {
        "technical_or_financial_candidate",
        "inline",
        "numbers",
        "repeated",
        "label",
        "short",
        "medium",
        "long",
    }
    assert len(corpus) == min(10, len(units))


def test_stratification_applies_technical_candidate_quota() -> None:
    units = tuple(_unit(index, f"Банк кредит {index}") for index in range(20)) + tuple(
        _unit(index + 20, f"Ordinary label {index}") for index in range(20)
    )
    corpus = select_corpus(units, size=20)
    assert category_counts(corpus)["technical_or_financial_candidate"] >= 15


def test_latency_uses_all_persisted_attempts() -> None:
    metrics = aggregate_latency_ms(
        [
            {
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": "2026-01-01T00:00:00.100000+00:00",
            },
            {
                "started_at": "2026-01-01T00:01:00+00:00",
                "finished_at": "2026-01-01T00:01:00.300000+00:00",
            },
            {"started_at": "2026-01-01T00:02:00+00:00", "finished_at": None},
        ]
    )
    assert metrics == {
        "request_count": 2,
        "mean_latency_ms": 200.0,
        "p50_latency_ms": 100.0,
        "p95_latency_ms": 300.0,
    }


def test_model_run_failure_isolated_from_other_model_results() -> None:
    def run_one(model: str):
        if model == "broken":
            raise RuntimeError("provider unavailable")
        return ([{"model": model, "target": "ok"}], {"model": model, "requests": 1})

    rows, summaries = execute_model_runs(("good-a", "broken", "good-b"), run_one)
    assert [row["model"] for row in rows] == ["good-a", "good-b"]
    assert [row["model_run_state"] for row in summaries] == ["COMPLETED", "FAILED", "COMPLETED"]
    assert summaries[1]["error_reason"] == "provider unavailable"


def test_cross_model_disagreement_and_review_columns_are_explicit() -> None:
    rows = [
        {
            "model": "proxy/a",
            "unit_id": "u1",
            "source": "Source",
            "reference": "Reference",
            "target": "alpha",
            "categories": "numbers",
            "reference_similarity": 0.1,
            "placeholder_ok": True,
            "numbers_ok": True,
        },
        {
            "model": "proxy/b",
            "unit_id": "u1",
            "source": "Source",
            "reference": "Reference",
            "target": "omega",
            "categories": "numbers",
            "reference_similarity": 0.2,
            "placeholder_ok": True,
            "numbers_ok": True,
        },
    ]
    assert cross_model_disagreement(rows) > 0
    review = _review_rows(rows)
    assert review[0]["output:proxy/a"] == "alpha"
    assert review[0]["reference_similarity:proxy/b"] == 0.2


def test_recommendations_are_human_confirmation_candidates_and_failures_are_visible() -> None:
    summaries = [
        {
            "model": "a",
            "model_run_state": "COMPLETED",
            "placeholder_integrity_pass_rate": 1.0,
            "successful_segment_rate": 1.0,
            "number_preservation_rate": 1.0,
            "mean_reference_similarity": 0.9,
            "mean_latency_ms": 100.0,
            "actual_cost": None,
            "estimated_cost": None,
        },
        {
            "model": "b",
            "model_run_state": "FAILED",
        },
    ]
    assert _recommend(summaries) == [
        {"model": "a", "role": "ELIGIBLE_BULK_CANDIDATE"},
        {"model": "b", "role": "FAILED"},
    ]


def test_cost_is_unknown_without_pricing_revision() -> None:
    assert _cost_summary(
        [{"actual_cost": None, "estimated_cost": 0.0, "pricing_revision": "unconfigured"}]
    ) == {"cost_status": "UNKNOWN", "estimated_cost": None, "actual_cost": None}


def test_preflight_discloses_workload_without_enabling_private_gate(monkeypatch) -> None:
    monkeypatch.delenv("ALLOW_PRIVATE_BENCHMARK", raising=False)
    summary = benchmark_preflight(b"immutable source", (), ("proxy/a", "proxy/b"))
    assert summary["total_expected_requests"] == 0
    assert summary["private_benchmark_gate"] is False


def _unit(index: int, source: str) -> TranslationUnit:
    tokens = (TextToken(source),)
    return TranslationUnit(
        unit_id=f"unit-{index}",
        external_id=f"external-{index}",
        language_pair=LanguagePair("ru", "en"),
        structural_kind="paragraph",
        order=index,
        source_tokens=tokens,
        target=TargetRevision(tokens, "source_artifact"),
        source_location=SourceLocation("synthetic", str(index)),
        source_fingerprint=token_fingerprint(tokens),
    )
