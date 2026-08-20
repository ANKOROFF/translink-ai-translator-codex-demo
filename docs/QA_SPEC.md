# QA specification

## Severity and delivery policy

`BLOCKER` means document integrity, coverage or reconstructability is not proven and delivery is impossible; it cannot be overridden. `ERROR` requires repair or an authorized profile-permitted exception with reason. `WARNING` enters review only when calibrated profile/rule thresholds are met. `INFO` is audit-only. Findings have stable rule code, subject IDs, evidence digest, ranking features, before/after values, severity, disposition and provenance.

|Family|Examples|Default|
|---|---|---|
|Integrity/coverage|source hash, ID/GUID/unit count, unprocessed input, non-target byte/part change|BLOCKER|
|Inline/reconstruction|missing, extra, duplicate, reordered or invalidly nested protected occurrence|BLOCKER|
|Content/provider|missing/empty target, invalid structured response, unsupported visible content|ERROR or BLOCKER when coverage is lost|
|Numeric|numbers, percentages, dates, units, currency|ERROR; locale-aware rule required|
|Terminology|required/forbidden approved term, equal-scope conflict|ERROR / grouped review|
|Consistency/language|unexpected target variation, language anomaly|WARNING after calibration|
|Renderer/template|mapping, formula/style/part invariants, final parse|BLOCKER / ERROR|
|Linguistic|semantic/style/grammar signal|WARNING; never clears deterministic findings|

Representative codes include `INT-001 SOURCE_MUTATED`, `INT-002 EXTERNAL_ID_CHANGED`, `INT-003 COVERAGE_INCOMPLETE`, `TAG-001 PARITY`, `TAG-002 TOPOLOGY`, `LIT-001 PROTECTED_LITERAL`, `LIT-002 INVENTED_LITERAL`, `LIT-003 MALFORMED_LITERAL`, `NUM-001 VALUE_MISSING`, `DATE-001 VALUE_CHANGED`, `TERM-001 REQUIRED_MISSING`, `OUT-001 UNSUPPORTED_VISIBLE_CONTENT`, `AI-001 INVALID_RESPONSE` and `COST-001 UNKNOWN_ATTEMPT`.

Phase 7 production ordering validates provider structure and CAT inline tokens first, restores only a complete source-derived protected-literal marker set, then compares numeric/date semantics and the persisted effective approved terms. Numeric extraction is multiplicity-aware and accepts locale-equivalent thousands/decimal formatting. A blocking finding rejects the candidate revision; the attempt, usage and redacted finding remain durable. Bounded orchestration retry may try the configured route policy, after which the job is `REVIEW_REQUIRED`, never `COMPLETED`.

## Exception queue and false-positive control

Rank by: integrity/placeholder blockers; missing content/model failures; terminology conflicts; numeric/unit issues; deterministic language/consistency anomalies; optional linguistic/history signals; high-salience unknown terms. Group repeated findings by rule plus normalized evidence and show affected counts/locations. A rule with poor measured precision is demoted to audit-only until adjusted. Profiles set locale, applicability and thresholds; sampling and reviewer disposition metrics are retained so noisy rules can be identified. Unknown terms are candidates, not one warning per occurrence.

Model self-reported confidence is uncalibrated metadata and has no authority to pass, fail or suppress review. Ranking may use deterministic QA, schema/provider failure, terminology conflicts, deliberate multi-route disagreement, heuristics and historical edit rates. Any composite quality score must expose these components and be calibrated against human outcomes; it is not called “probability correct.”

Automated repair is target-local, bounded and recorded. It cannot modify source, IDs, placeholder payload, adapter structure or a human-approved target. Final QA runs against the rendered artifact and processing manifest, not only in-memory units.
