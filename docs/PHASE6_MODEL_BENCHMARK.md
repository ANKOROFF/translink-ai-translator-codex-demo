# Phase 6 — real-model benchmark harness

## Corpus and reproducibility

The harness reads the immutable real MQXLIFF, extracts existing CAT units with the production adapter, and selects 135 units deterministically. It excludes pathological segments above 800 source characters and applies overlapping quotas for short labels, medium/long text, numeric cases, inline tags, technical/financial candidates and genuinely repeated sources. `run_manifest.json` records external IDs, portable IDs, source fingerprints and the resulting category counts so the exact sample is reproducible.

The existing target is retained as production reference evidence, not a linguistic oracle. Character similarity (`SequenceMatcher`) is only a triage metric for review-sample ranking; it cannot select a route alone.

## Execution and gate

The harness uses existing `BatchPlanner`, `ModelRouter`, `ProxyAPIProvider`, persisted batch workflow, structured validation and usage ledger; it does not create a second translation stack. Every model has a separate runtime database/artifact root under the ignored benchmark output. Models come only from `BENCHMARK_MODELS`, maximum three, and are not substituted automatically.

Execution requires both a key and a deliberate private-data gate:

```bash
export PROXYAPI_API_KEY='...'
export ALLOW_PRIVATE_BENCHMARK=1
export BENCHMARK_MODELS='provider/model-a,provider/model-b'
.venv/bin/python -m translink.benchmark
```

Before the gate is checked, it prints a non-network pre-flight summary: source SHA, selected segment count, model IDs, estimated requests per model and total requests, gate status, and prompt revision. Without all three values it stops before any customer content is sent. Normal pytest remains offline.

## Output and metrics

Each run writes `output/benchmarks/<run-id>/` (gitignored): `run_manifest.json`, `benchmark_summary.csv`, `segment_results.csv`, `review_sample.csv`, and `benchmark_report.md`. Metrics include successful/structured response rate, placeholder integrity, multiplicity-aware number preservation (with decimal comma/dot normalization), empty output, untranslated-source anomaly, reference similarity, request/token/cost fields, and aggregate persisted execution latency (mean, p50, p95, request count). Generated inline integrity is checked against source/protected placeholders and existing deterministic provider validation; the old target is linguistic reference evidence only.

Cost is `UNKNOWN`, rather than falsely reported as zero, when no pricing revision supplies an actual or estimated monetary value. Tokens and request counts remain reported. A failed model run is recorded as `FAILED` with a bounded redacted reason; successful runs from other models remain intact.

`review_sample.csv` contains approximately 30 informative rows ranked using both disagreement with the production reference and cross-model disagreement. It includes explicit `output:<exact-model-id>` and `reference_similarity:<exact-model-id>` columns, source, reference, category labels and deterministic QA status. It is evidence for terminology, number/unit, placeholder and style differences, not an automatic LLM judge.

## Recommendation policy

Only models with 100% successful and placeholder-safe responses plus at least 98% number preservation are eligible. The machine report can assign `ELIGIBLE_BULK_CANDIDATE`, `ELIGIBLE_HARD_CANDIDATE`, `NOT_RECOMMENDED`, or `FAILED`; reliability comes first, followed by reference/disagreement evidence, latency and cost when known. These are not final routes: human review of the pack must confirm any production selection, and quality outweighs minor cost differences.

## Current status

The Phase 5 synthetic ProxyAPI network smoke passed. The hardened harness and offline tests are complete, but no real comparative run has been performed and no customer content has been transmitted. Final model routing requires the explicit private gate and subsequent human review.
