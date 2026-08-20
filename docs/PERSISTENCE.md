# Persistence and artifact storage

## Phase 3 implemented local execution boundary

The first implementation is intentionally smaller than the conceptual repository list below. Schema version 1 contains local `jobs`, `artifacts`, `job_artifacts`, `units`, `results`, `attempts` and `job_events`, plus `schema_info`. It uses stdlib `sqlite3` with WAL, foreign keys, a busy timeout and explicit transactions. Results are keyed by unit plus deterministic execution fingerprint; they are job-local execution reuse, not TM and never enter approved knowledge automatically.

The implemented artifact protocol is: temp write + `fsync` + SHA-256 verification → no-replace atomic publication into a content-addressed store → SQLite artifact/link transaction. A publish-before-DB crash can leave an unreferenced blob; it cannot produce a DB pointer to a temporary/nonexistent file. Resume verifies a registered output hash; missing output is rerendered from durable results without re-executing units. See [Phase 3 evidence](PHASE3_PERSISTENCE_AND_RESUME.md) for schema, crash tests and the exact at-least-once boundary.

Schema version 2 adds `batches`, `batch_units`, `batch_attempts` and `usage_records`. A completed batch transaction appends all included unit targets, finalizes the attempt, records provider-neutral usage and marks the batch durable. The v1→v2 migration is explicit; unsupported later versions fail.

## Local repositories

MVP jobs use one SQLite database per workstation with WAL, foreign keys, busy timeout and explicit transactions. Conceptual tables are `jobs`, `job_events`, `artifacts`, `artifact_links`, `extraction_manifests`, `unit_chunks/units`, `target_revisions`, `qa_findings`, `review_decisions`, `execution_attempts`, `profiles`, `template_profiles`, local knowledge cache metadata and approval outbox. There are no persisted generic `documents`, `parts` or `nodes`; exact structure is adapter state.

Units are inserted/read in bounded chunks and source token data is stored once. Adapter state stores reconstruction addresses/payload references, not a second canonical tree or duplicated source document. Workflows page units and keep only current batches plus bounded context in Python memory. Adapters process ZIP/XML parts incrementally when appropriate. A normal secure XML tree is acceptable for the observed 6,820-unit MQXLIFF after a memory-budget test; “streaming everywhere” is not a contract.

## Crash-safe state and external attempts

Job and unit transitions follow `DATA_MODEL.md`. A lease is a recoverable scheduling hint, never proof that work completed. Before an external call, a transaction records fingerprint, route/input digests, estimate and `planned`; immediately before dispatch it records `in_flight`. On response, one transaction appends the response-derived target revisions and deterministic QA, records provider IDs/usage/cost/result digest and marks the attempt `committed`. Completed fingerprints are reusable and immutable.

Exactly-once is not claimed. On restart:

- reclaim stale `planned` attempts without external risk;
- for stale `in_flight`, query provider status/idempotency when supported; otherwise mark outcome/cost `unknown` and follow an explicit retry policy;
- resume committed targets without another provider call;
- rerun deterministic QA/render after their last missing checkpoint;
- never replace an earlier received target merely because a later attempt failed.

Crash after a provider response but before the commit remains an unavoidable uncertainty without provider support. Crash after DB commit but before render is safe because rendering starts from immutable input into a new artifact. A corrupt or failed render is retained as non-deliverable diagnostic material under short retention; it never replaces a validated artifact.

## Physical artifact store

Under `%LOCALAPPDATA%\TranslinkAI\data` use separate `blobs/`, `adapter-state/`, `work/`, `quarantine/`, `database/` and `logs/` locations. Blobs are content-addressed by SHA-256 and record size/MIME/detection result. An upload is copied once and immutable; source paths are provenance only. Derived artifacts and reports are new blobs linked by typed relations. Completed deliverables are also exported to a user-selected project folder; cleanup never touches that external export.

Filesystem/SQLite registration is two-phase:

1. write to a same-volume uniquely named work file, flush/close, compute hash and validate;
2. atomically rename/deduplicate into the content-addressed store;
3. commit the artifact row/link/checkpoint in SQLite.

A crash before step 3 leaves an unreferenced blob that startup garbage collection can quarantine. The database is never committed to a work path. Cleanup marks unreferenced blobs in a transaction, moves them to quarantine, then deletes only after a grace period; reference counts are derived from rows, not trusted counters.

## Retention, backup and migrations

Retention is visible and profile/organization configurable. Safe pilot defaults are: incomplete work files older than 24 hours are quarantined; failed/cancelled job intermediates expire after 30 days; completed-job intermediate/model diagnostic artifacts expire after 30 days; local source and deliverable-cache blobs expire after 90 days only after a seven-day in-app warning. Pinned/legal-hold jobs never expire. Audit metadata, hashes, decisions and cost records may remain after content deletion under the privacy policy. A user can “delete job content now”; deletion is audited and exported files outside the store are explicitly out of scope.

Backups are SQLite-consistent snapshots plus a manifest of referenced blobs/adapter state. Restore verifies hashes and schema version. Schema migrations are ordered, transactional where SQLite permits, backed up before upgrade and tested both forward and from the oldest supported pilot version; destructive content migrations require an application-level copy/swap and health check.

Schema v4 adds local approved terminology, append-oriented term revision history, explicit job `project_id`/`client_id`/`domain`, and batch terminology provenance (`terminology_fingerprint`, sorted effective term IDs, prompt revision). A persisted batch is reusable only when both its structural plan and complete execution fingerprint still match.

Schema v5 adds append-oriented `qa_findings` and an explicit `REVIEW_REQUIRED` terminal-for-automatic-processing state. A QA rejection atomically finalizes the provider attempt as `QA_REJECTED`, records actual usage and redacted findings, and sets the batch to retryable or review-required without inserting an active target result. Pass-through results use the normal immutable result table and unit durable state but intentionally create no provider attempt or usage record.

Schema v6 creates an empty `job_glossaries` owner row transactionally with every job, then persists merged `job_glossary_terms`, per-source aggregated occurrences, append-oriented decision history, conflicts, complete revision/fingerprint, mandatory fingerprint and immutable XLSX artifact link. Reprocessing the same source uses stable merge/occurrence keys; candidate decisions are not reset and candidate-only changes do not alter mandatory execution identity.

The central knowledge service has its own repository and backup boundary. SQLite files are never synchronized between PCs. Local approval outbox commands and knowledge snapshots use revision tokens; jobs continue offline against a recorded cache revision.
