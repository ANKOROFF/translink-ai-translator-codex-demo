"""Reproducible, explicitly gated private MQXLIFF model benchmark harness."""

from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path

from translink.adapters.mqxliff import MQXLIFFAdapter
from translink.core.models import InlineToken, TextToken, Token, TranslationUnit
from translink.providers import ModelRouter, ProxyAPIConfig, ProxyAPIProvider
from translink.providers.contract import Route
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.workflows import MQXLIFFProviderJobWorkflow

DEFAULT_SAMPLE_SIZE = 135
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_TECHNICAL_OR_FINANCIAL = re.compile(
    r"\b(?:банк|кредит|сч[её]т|плат[её]ж|валют|процент|ставк|договор|"
    r"комисси|актив|обязательств|финанс|bank|credit|account|payment|currency|"
    r"interest|rate|contract|commission|asset|liabilit)\w*\b",
    re.IGNORECASE,
)
_STRATA = (
    "technical_or_financial_candidate",
    "inline",
    "numbers",
    "repeated",
    "label",
    "short",
    "medium",
    "long",
)
_STRATUM_QUOTA = 15


@dataclass(frozen=True, slots=True)
class BenchmarkSegment:
    unit_id: str
    external_id: str
    source_fingerprint: str
    source: str
    reference: str
    categories: tuple[str, ...]


def require_private_benchmark_gate() -> tuple[str, ...]:
    if os.getenv("ALLOW_PRIVATE_BENCHMARK") != "1":
        raise RuntimeError(
            "ALLOW_PRIVATE_BENCHMARK=1 is required before private benchmark execution"
        )
    if not os.getenv("PROXYAPI_API_KEY"):
        raise RuntimeError("PROXYAPI_API_KEY is required before private benchmark execution")
    models = tuple(
        model.strip() for model in os.getenv("BENCHMARK_MODELS", "").split(",") if model.strip()
    )
    if not models:
        raise RuntimeError("BENCHMARK_MODELS must contain one to three configured model IDs")
    if len(models) > 3:
        raise RuntimeError("BENCHMARK_MODELS supports a maximum of three models")
    return models


def select_corpus(
    units: tuple[TranslationUnit, ...], size: int = DEFAULT_SAMPLE_SIZE
) -> tuple[BenchmarkSegment, ...]:
    """Stratify deterministically, then fill by SHA-256 unit ordering; never mutate CAT segmentation."""
    candidates = [
        segment_from_unit(unit) for unit in units if 1 <= len(_text(unit.source_tokens)) <= 800
    ]
    source_counts: dict[str, int] = {}
    for item in candidates:
        source_counts[item.source] = source_counts.get(item.source, 0) + 1
    candidates = [
        replace(item, categories=(*item.categories, "repeated"))
        if source_counts[item.source] > 1
        else item
        for item in candidates
    ]
    selected: dict[str, BenchmarkSegment] = {}
    # A quota is a selection target, not a partition: one CAT unit can cover several
    # risks. Prefer currently unselected units so overlap does not consume the corpus.
    for category in _STRATA:
        bucket = sorted(
            (item for item in candidates if category in item.categories), key=_stable_key
        )
        for item in [*filter(lambda item: item.unit_id not in selected, bucket), *bucket]:
            if (
                sum(category in candidate.categories for candidate in selected.values())
                >= _STRATUM_QUOTA
            ):
                break
            selected[item.unit_id] = item
    for item in sorted(candidates, key=_stable_key):
        if len(selected) >= size:
            break
        selected[item.unit_id] = item
    return tuple(sorted(selected.values(), key=lambda item: item.unit_id))[:size]


def category_counts(corpus: tuple[BenchmarkSegment, ...]) -> dict[str, int]:
    """Return transparent overlapping stratum coverage for the manifest/report."""
    return {
        category: sum(category in segment.categories for segment in corpus) for category in _STRATA
    }


def segment_from_unit(unit: TranslationUnit) -> BenchmarkSegment:
    source, reference = _text(unit.source_tokens), _text(unit.target.tokens)
    categories: list[str] = []
    length = len(source)
    if any(isinstance(token, InlineToken) for token in unit.source_tokens):
        categories.append("inline")
    if _NUMBER.search(source):
        categories.append("numbers")
    if length <= 30:
        categories.extend(("short", "label"))
    elif length <= 140:
        categories.append("medium")
    else:
        categories.append("long")
    if _TECHNICAL_OR_FINANCIAL.search(source):
        categories.append("technical_or_financial_candidate")
    return BenchmarkSegment(
        unit.unit_id,
        unit.external_id,
        unit.source_fingerprint,
        source,
        reference,
        tuple(categories),
    )


def calculate_metrics(rows: list[dict[str, object]]) -> dict[str, object]:
    count = len(rows) or 1
    similarities = [float(row["reference_similarity"]) for row in rows]
    return {
        "segments": len(rows),
        "successful_segment_rate": sum(bool(row["target"]) for row in rows) / count,
        "placeholder_integrity_pass_rate": sum(bool(row["placeholder_ok"]) for row in rows) / count,
        "number_preservation_rate": sum(bool(row["numbers_ok"]) for row in rows) / count,
        "empty_or_omitted_rate": sum(not bool(row["target"]) for row in rows) / count,
        "untranslated_source_anomaly_rate": sum(bool(row["untranslated_source"]) for row in rows)
        / count,
        "mean_reference_similarity": sum(similarities) / count,
        "min_reference_similarity": min(similarities, default=0.0),
    }


def numbers_preserved(source: str, target: str) -> bool:
    """Compare numeric values as multisets; comma/dot decimals are equivalent only."""
    return _normalized_numbers(source) == _normalized_numbers(target)


def _normalized_numbers(value: str) -> Counter[str]:
    return Counter(match.group(0).replace(",", ".") for match in _NUMBER.finditer(value))


def aggregate_latency_ms(attempts: object) -> dict[str, float | int | None]:
    """Summarize persisted batch-attempt elapsed time, without provider-instance state."""
    values: list[float] = []
    for attempt in attempts:  # sqlite Row and mapping both support subscription.
        started, finished = attempt["started_at"], attempt["finished_at"]
        if finished is None:
            continue
        values.append(
            (datetime.fromisoformat(finished) - datetime.fromisoformat(started)).total_seconds()
            * 1000
        )
    if not values:
        return {
            "request_count": 0,
            "mean_latency_ms": None,
            "p50_latency_ms": None,
            "p95_latency_ms": None,
        }
    ordered = sorted(values)
    return {
        "request_count": len(values),
        "mean_latency_ms": round(sum(values) / len(values), 3),
        "p50_latency_ms": round(_percentile(ordered, 0.50), 3),
        "p95_latency_ms": round(_percentile(ordered, 0.95), 3),
    }


def _percentile(ordered: list[float], percentile: float) -> float:
    return ordered[max(0, math.ceil(percentile * len(ordered)) - 1)]


def cross_model_disagreement(variants: list[dict[str, object]]) -> float:
    """Largest pairwise text disagreement; triage only, not a linguistic quality score."""
    targets = [str(item["target"]).casefold() for item in variants]
    if len(targets) < 2:
        return 0.0
    return round(
        max(
            1.0 - SequenceMatcher(None, left, right).ratio()
            for index, left in enumerate(targets)
            for right in targets[index + 1 :]
        ),
        4,
    )


def execute_model_runs(
    models: tuple[str, ...], run_one
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Isolate independent model runs so one remote failure cannot erase prior evidence."""
    rows: list[dict[str, object]] = []
    summaries: list[dict[str, object]] = []
    for model in models:
        try:
            model_rows, summary = run_one(model)
        except Exception as exc:  # Each configured model has an independent local runtime.
            summaries.append(
                {"model": model, "model_run_state": "FAILED", "error_reason": _safe_error(exc)}
            )
            continue
        rows.extend(model_rows)
        summaries.append({"model_run_state": "COMPLETED", **summary})
    return rows, summaries


def run_benchmark(
    source_path: Path, output_root: Path, models: tuple[str, ...] | None = None
) -> Path:
    raw = source_path.read_bytes()
    extraction = MQXLIFFAdapter().extract_bytes(raw)
    corpus = select_corpus(extraction.units)
    configured_models = models or _configured_models()
    preflight = benchmark_preflight(raw, corpus, configured_models)
    print(json.dumps(preflight, ensure_ascii=False, sort_keys=True))
    # The explicit gate comes after the non-network pre-flight so planned spend is visible.
    models = models or require_private_benchmark_gate()
    if len(models) > 3:
        raise RuntimeError("maximum three models")
    run_id = (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + sha256("|".join(models).encode()).hexdigest()[:8]
    )
    output = output_root / run_id
    output.mkdir(parents=True, exist_ok=False)
    manifest = {
        "run_id": run_id,
        "source_sha256": sha256(raw).hexdigest(),
        "prompt_revision": "translation_prompt_v1",
        "models": models,
        "units": [asdict(item) for item in corpus],
        "category_counts": category_counts(corpus),
        "preflight": preflight,
        "review_columns": {f"output:{model}": model for model in models},
    }
    _write_json(output / "run_manifest.json", manifest)
    config = ProxyAPIConfig.from_environment()
    if config is None:
        raise RuntimeError("PROXYAPI_API_KEY disappeared before benchmark execution")

    def run_one(model: str) -> tuple[list[dict[str, object]], dict[str, object]]:
        provider = ProxyAPIProvider(
            config.__class__(
                config.api_key,
                model=model,
                base_url=config.base_url,
                connect_timeout=config.connect_timeout,
                read_timeout=config.read_timeout,
                route_revision=f"proxyapi:{model}:translation_prompt_v1",
            )
        )
        router = ModelRouter(
            {
                "bulk_translation": Route(
                    "bulk_translation", provider.config.route_revision, provider
                ),
                "hard_retry": Route("hard_retry", provider.config.route_revision, provider),
            }
        )
        workflow = MQXLIFFProviderJobWorkflow(
            output / "runtime" / _slug(model),
            router,
            BatchPlanner(BatchPlannerConfig(max_units=10, max_estimated_tokens=1800)),
        )
        try:
            artifact = workflow.register_source(source_path)
            job_id = workflow.create_job(artifact, profile_fingerprint="benchmark-v1")
            workflow.extract_job(job_id)
            workflow.plan_batches(
                job_id, selected_unit_ids=frozenset(item.unit_id for item in corpus)
            )
            workflow.process_batched_job(job_id)
            rows = _collect_rows(workflow, job_id, extraction.units, corpus, model)
            metric = calculate_metrics(rows)
            usage = workflow.store.usage(job_id)
            latency = aggregate_latency_ms(workflow.store.batch_attempts(job_id))
            summary = {
                "model": model,
                **metric,
                **latency,
                "input_tokens": sum(
                    row["reported_input_tokens"] or row["estimated_input_tokens"] for row in usage
                ),
                "output_tokens": sum(
                    row["reported_output_tokens"] or row["estimated_output_tokens"] for row in usage
                ),
                **_cost_summary(usage),
            }
            return rows, summary
        finally:
            workflow.close()

    all_rows, summaries = execute_model_runs(models, run_one)
    _write_csv(output / "segment_results.csv", all_rows)
    for recommendation in _recommend(summaries):
        next(item for item in summaries if item["model"] == recommendation["model"])[
            "recommendation"
        ] = recommendation["role"]
    _write_csv(output / "benchmark_summary.csv", summaries)
    _write_csv(output / "review_sample.csv", _review_rows(all_rows))
    (output / "benchmark_report.md").write_text(_report(manifest, summaries), encoding="utf-8")
    return output


def _collect_rows(
    workflow,
    job_id: str,
    all_units: tuple[TranslationUnit, ...],
    corpus: tuple[BenchmarkSegment, ...],
    model: str,
) -> list[dict[str, object]]:
    by_id = {unit.unit_id: unit for unit in all_units}
    checkpoints = {unit.adapter_external_id: unit for unit in workflow.store.units(job_id)}
    rows = []
    for segment in corpus:
        unit = by_id[segment.unit_id]
        checkpoint = checkpoints[unit.external_id]
        result = workflow.store.latest_result(checkpoint.unit_id)
        target = _text(result.tokens) if result else ""
        rows.append(
            {
                "model": model,
                "unit_id": segment.unit_id,
                "source": segment.source,
                "reference": segment.reference,
                "target": target,
                "categories": ";".join(segment.categories),
                "reference_similarity": round(
                    SequenceMatcher(None, segment.reference.casefold(), target.casefold()).ratio(),
                    4,
                ),
                # Source inline tokens are the structural authority. The old CAT target
                # remains linguistic reference evidence only; strict provider validation
                # already checks its protected request contract before persistence.
                "placeholder_ok": placeholders_match_source(
                    unit.source_tokens, result.tokens if result else ()
                ),
                "numbers_ok": numbers_preserved(segment.source, target),
                "untranslated_source": target.casefold() == segment.source.casefold(),
            }
        )
    return rows


def _review_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    grouped: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        grouped.setdefault(str(row["unit_id"]), []).append(row)
    review: list[dict[str, object]] = []
    for unit_id, variants in grouped.items():
        first = variants[0]
        record: dict[str, object] = {
            "unit_id": unit_id,
            "source": first["source"],
            "reference": first["reference"],
            "categories": first["categories"],
            "mean_reference_similarity": round(
                sum(float(item["reference_similarity"]) for item in variants) / len(variants), 4
            ),
            "qa_placeholder_all_pass": all(bool(item["placeholder_ok"]) for item in variants),
            "qa_numbers_all_pass": all(bool(item["numbers_ok"]) for item in variants),
            "cross_model_disagreement": cross_model_disagreement(variants),
        }
        for item in variants:
            model = str(item["model"])
            record[f"output:{model}"] = item["target"]
            record[f"reference_similarity:{model}"] = item["reference_similarity"]
        review.append(record)
    return sorted(
        review,
        key=lambda row: (
            -float(row["cross_model_disagreement"]),
            float(row["mean_reference_similarity"]),
            -len(str(row["source"])),
        ),
    )[:30]


def _recommend(summaries: list[dict[str, object]]) -> list[dict[str, str]]:
    """Eligibility is a machine shortlist; human review confirms any production route."""
    eligible = [
        item
        for item in summaries
        if item.get("model_run_state") == "COMPLETED"
        and item["placeholder_integrity_pass_rate"] == 1.0
        and item["successful_segment_rate"] == 1.0
        and item["number_preservation_rate"] >= 0.98
    ]
    ordered = sorted(
        eligible,
        key=lambda item: (
            -float(item["mean_reference_similarity"]),
            float(item["mean_latency_ms"] or float("inf")),
            float(item["actual_cost"] or item["estimated_cost"] or float("inf")),
        ),
    )
    result = []
    for index, item in enumerate(ordered):
        role = (
            "ELIGIBLE_BULK_CANDIDATE"
            if index == 0
            else "ELIGIBLE_HARD_CANDIDATE"
            if index == 1
            else "NOT_RECOMMENDED"
        )
        result.append({"model": str(item["model"]), "role": role})
    for item in summaries:
        if item["model"] not in {row["model"] for row in result}:
            result.append(
                {
                    "model": str(item["model"]),
                    "role": "FAILED"
                    if item.get("model_run_state") == "FAILED"
                    else "NOT_RECOMMENDED",
                }
            )
    return result


def _text(tokens: tuple[Token, ...]) -> str:
    return "".join(
        token.text if isinstance(token, TextToken) else f"[[{token.kind}]]" for token in tokens
    )


def _placeholder_signature(tokens: tuple[Token, ...]) -> tuple[tuple[str, str | None], ...]:
    return tuple((token.kind, token.pair_id) for token in tokens if isinstance(token, InlineToken))


def placeholders_match_source(
    source_tokens: tuple[Token, ...], target_tokens: tuple[Token, ...]
) -> bool:
    return _placeholder_signature(source_tokens) == _placeholder_signature(target_tokens)


def _stable_key(item: BenchmarkSegment) -> str:
    return sha256(item.unit_id.encode()).hexdigest()


def _slug(value: str) -> str:
    return sha256(value.encode()).hexdigest()[:12]


def _configured_models() -> tuple[str, ...]:
    return tuple(
        model.strip() for model in os.getenv("BENCHMARK_MODELS", "").split(",") if model.strip()
    )


def benchmark_preflight(
    raw: bytes, corpus: tuple[BenchmarkSegment, ...], models: tuple[str, ...]
) -> dict[str, object]:
    """Non-network disclosure of the exact private-data workload before gate enforcement."""
    batches_per_model = math.ceil(len(corpus) / 10)
    return {
        "source_sha256": sha256(raw).hexdigest(),
        "segment_count": len(corpus),
        "models": list(models),
        "estimated_requests_per_model": batches_per_model,
        "total_expected_requests": batches_per_model * len(models),
        "private_benchmark_gate": os.getenv("ALLOW_PRIVATE_BENCHMARK") == "1",
        "prompt_revision": "translation_prompt_v1",
    }


def _cost_summary(usage: object) -> dict[str, float | str | None]:
    rows = list(usage)
    known_actual = rows and all(row["actual_cost"] is not None for row in rows)
    configured_estimate = rows and all(row["pricing_revision"] != "unconfigured" for row in rows)
    if known_actual:
        return {
            "cost_status": "ACTUAL",
            "estimated_cost": sum(float(row["estimated_cost"]) for row in rows),
            "actual_cost": sum(float(row["actual_cost"]) for row in rows),
        }
    if configured_estimate:
        return {
            "cost_status": "ESTIMATED",
            "estimated_cost": sum(float(row["estimated_cost"]) for row in rows),
            "actual_cost": None,
        }
    return {"cost_status": "UNKNOWN", "estimated_cost": None, "actual_cost": None}


def _safe_error(exc: Exception) -> str:
    """Persist a bounded diagnostic without accidentally carrying an environment secret."""
    message = str(exc).replace("\n", " ")[:300]
    secret = os.getenv("PROXYAPI_API_KEY")
    if secret:
        message = message.replace(secret, "[REDACTED]")
    return message or type(exc).__name__


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        fieldnames = list(dict.fromkeys(key for row in rows for key in row))
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _report(manifest: dict, summaries: list[dict[str, object]]) -> str:
    lines = [
        "# Model benchmark",
        "",
        f"Corpus: {len(manifest['units'])} units; prompt: {manifest['prompt_revision']}.",
        "",
        "|Model|State|Success|Placeholder|Numbers|Reference similarity|Requests|Latency p50/p95|Cost|",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    lines += [
        f"|{row['model']}|{row['model_run_state']}|{row.get('successful_segment_rate', 0):.1%}|{row.get('placeholder_integrity_pass_rate', 0):.1%}|{row.get('number_preservation_rate', 0):.1%}|{row.get('mean_reference_similarity', 0):.3f}|{row.get('request_count', 0)}|{row.get('p50_latency_ms', 'n/a')}/{row.get('p95_latency_ms', 'n/a')}|{row.get('cost_status', 'UNKNOWN')}|"
        for row in summaries
    ]
    lines += [
        "",
        "Reference similarity and cross-model disagreement are triage evidence only. Human review confirms any production route.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    root = Path(__file__).parents[2]
    try:
        print(
            run_benchmark(
                root / "samples/raw/private-golden.mqxliff",
                root / "output/benchmarks",
            )
        )
    except RuntimeError as exc:
        print(f"benchmark not run: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
