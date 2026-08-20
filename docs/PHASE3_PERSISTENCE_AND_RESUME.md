# Phase 3 — crash-safe local persistence and resumability

## Scope

Phase 3 adds the smallest local execution boundary around the proven MQXLIFF adapter. It uses only stdlib `sqlite3`, filesystem blobs and the deterministic `MockTranslator`. It adds no provider/API call, UI, TM/termbase, shared knowledge service, DOCX or packaging.

`MQXLIFFJobWorkflow` is a library API for source registration, job creation, deterministic extraction, unit processing, render/final validation and resume. It re-extracts immutable source when adapter state is needed; this is deliberate. The durable result checkpoint, not extraction, is the paid-work boundary in a future provider implementation.

## Durable state

Phase 3 introduced schema version `1`; Phase 4 upgrades it explicitly to version `2` for batch/usage records. The Phase 3 base tables contain only local runtime concepts:

|Table|Purpose|
|---|---|
|`schema_info`|explicit compatible schema version|
|`artifacts`, `job_artifacts`|immutable content-addressed source/derived blobs and current job output link|
|`jobs`|job identity, language pair, profile fingerprint, correlation ID and state|
|`units`|adapter external identity, source fingerprint/order, active result and unit checkpoint state|
|`results`|immutable target representation keyed by unit plus execution fingerprint|
|`attempts`|append-oriented unit attempt history, session, state and redacted failure fields|
|`job_events`|small append-only state/audit trace|

Job states are `CREATED → EXTRACTED → PROCESSING → RENDERING → VALIDATING_OUTPUT → COMPLETED`; invalid transitions fail explicitly. Unit states are `PENDING`, `IN_PROGRESS`, `RESULT_DURABLE`, `QA_PASSED` and reserved `QA_FAILED`. One unit is a checkpoint in this phase; a future batch can reference multiple units without changing the durable result rule.

SQLite opens with foreign keys, WAL, a 5-second busy timeout, explicit `BEGIN IMMEDIATE` transactions and UTC ISO-8601 timestamps. UUID4 is used as an opaque local ID because stdlib Python 3.12 has no UUIDv7 generator; ordering is carried by timestamps/order indexes. Unsupported schema versions fail rather than silently recreating the database.

## Artifact protocol

Artifact bytes are never stored in SQLite. `ArtifactStore` copies source/derived bytes into `<runtime>/artifacts/<sha-prefix>/<sha256>`, verifies size and SHA-256, and never overwrites a source. It writes a same-volume temporary file, `fsync`s and verifies it, atomically publishes it with a no-replace hard-link operation, then records the artifact/link in SQLite. A failure before publish cleans the temporary file; a failure after publish but before the SQLite commit can leave an unreferenced immutable blob, never a DB row that points at a work file.

On resume, a registered output is hash-verified before use. If it is missing/corrupt, the workflow rerenders it from durable unit results and relinks a verified derived artifact; it does not retranslate units. Basic retention/quarantine policy remains future operational work.

## Checkpoint and crash semantics

For each unit, the execution fingerprint includes source fingerprint, language pair, profile fingerprint, route fingerprint and prompt/schema revision placeholder. Source equality alone is never enough for reuse.

```text
transaction: mark unit IN_PROGRESS + append IN_FLIGHT attempt
deterministic/provider work outside transaction
transaction: append/reuse durable result + mark attempt COMMITTED + unit RESULT_DURABLE
render immutable source into a new artifact; publish/hash it
transaction: register/link artifact
round-trip validate -> units QA_PASSED -> job COMPLETED
```

Fresh-process recovery changes stale `IN_PROGRESS` units back to `PENDING` and records `IN_FLIGHT` attempts as `UNKNOWN`. A durable matching result is skipped. This gives durable local reuse and at-least-once external-work semantics, not exactly-once: a future process may crash after a provider responds or charges but before the second transaction. Provider-native idempotency/status lookup will reduce that risk later; Phase 3 does not claim to eliminate it.

## Crash evidence

The public restart test creates 100 synthetic MQXLIFF units:

```text
100 units
73 results durably committed
injected crash
new workflow + new SQLite connection
27 units processed
0 of the prior 73 reprocessed
100/100 completed
```

It uses `MockTranslator.invocations` only as a test spy; the resumed workflow is reconstructed from disk. Other adversarial tests cover crash before result commit (the one in-flight unit is correctly retried), temporary render failure (no output DB record), crash after output registration (stored output is revalidated without translation), deleted registered output (rerender only), stale attempts, duplicate input registration and invalid job transitions.

## Real MQXLIFF evidence and performance

The private 11.6 MB MemoQ artifact was copied into the artifact store, extracted into 6,820 durable unit checkpoints, processed with identity MockTranslator, rendered and validated. The source SHA stayed `4463203763cc9eeaf11fce70ba466ff5b2f3c8d3b57ea77cb1ac6568b5eaf93f`.

One local Linux/Python 3.12 measurement:

|Operation|Time|
|---|---:|
|source registration/content-addressed copy|0.375 s|
|extraction plus unit checkpoint insert|2.408 s|
|6,820 deterministic result commits|7.368 s|
|completed-unit resume scan|0.021 s|
|render plus final validation|9.226 s|

The adapter still re-extracts source in the current unit-resident implementation. Persistence prevents repeated completed translation work, but this is not yet a large-document streaming/memory guarantee.

## Commands

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
git diff --check
```

## Next milestone

M5 only: bounded persisted batching, execution cost ledger and provider-route contracts exercised with a MockProvider, still without ProxyAPI.
