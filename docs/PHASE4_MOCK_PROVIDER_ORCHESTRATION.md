# Phase 4 — persisted batch orchestration with MockProvider

## Implemented boundary

Phase 4 adds one provider-neutral operation: `translate(TranslationBatchRequest) -> TranslationBatchResponse`. Requests contain only language pair, ordered portable segment tokens, protected tokens, bounded context, route/schema/constraints revisions and opaque request/batch IDs. They never contain MQXLIFF XML, adapter state, file bytes or database records.

`MockProvider` implements the same contract used by a future gateway adapter. Its deterministic modes are identity, marker, fail-once, malformed, partial and timeout. `ModelRouter` resolves only named `bulk_translation` and `hard_retry` routes; terminology research and linguistic QA remain unimplemented.

## Batches and persistence

`BatchPlanner` does not re-segment MQXLIFF CAT units. It groups their existing order deterministically using `max_units` and a documented approximation of one token per four text characters plus four per protected inline token. Default bounds are 10 units and 2,000 estimated tokens. Batch fingerprint includes membership/order/source fingerprints, planner revision and route revision. Batch execution fingerprint additionally includes language/profile/route/schema/constraints input.

Schema v2 adds `batches`, `batch_units`, `batch_attempts` and `usage_records`. A completed batch transaction appends all unit target revisions, finalizes the provider attempt, records provider-neutral usage and marks the batch durable together. Unit results remain the rendering source of truth. Usage records store route/provider, unit counts, estimated/reported token fields, estimated/actual cost, currency and pricing revision; MockProvider reports deterministic zero cost.

## Validation, retries and crash semantics

Structured response validation rejects mismatched request/batch IDs, missing/duplicate/unknown units, empty targets, changed protected placeholder signatures and invalid `bpt/ept` pairs before any target is persisted. Invalid/malformed and transient outcomes are recorded as failed attempts. The policy allows one bulk attempt, then one hard route attempt; exhaustion raises `RouteExhausted` and leaves no output artifact.

```text
commit IN_FLIGHT batch attempt
provider call outside SQLite
strict response validation
commit all unit results + usage + COMMITTED attempt + durable batch
```

Crash after provider response but before the second transaction may call the provider again after a fresh-runtime resume. Crash after the durable transaction never calls that batch again. This is at-least-once external execution, not exactly-once. QA/render resumes reuse durable unit targets and never admit them to TM or terminology.

## Evidence

The synthetic end-to-end restart test uses 100 units, 10 batches:

```text
3 durable batches / 3 provider calls
CRASH
fresh workflow + SQLite connection
7 remaining batches / 7 calls
10 total calls, not 13
```

The real 6,820-unit MemoQ artifact plans to 37 batches at `max_units=250` because the 2,000-token character approximation binds first for some groups. Identity MockProvider flow renders/validates successfully and preserves raw SHA `4463203763cc9eeaf11fce70ba466ff5b2f3c8d3b57ea77cb1ac6568b5eaf93f`.

One local Linux/Python 3.12 measurement recorded batch planning at 2.317 s, 37 batch calls plus atomic result/usage commits at 3.518 s, and render/final validation at 9.267 s. The batch transaction eliminates the Phase 3 one-result-per-transaction cost while retaining unit-level durable result rows.

## Next milestone

M6 only: a ProxyAPI adapter behind this established contract, capability/error/usage normalization and separately approved controlled smoke testing.
