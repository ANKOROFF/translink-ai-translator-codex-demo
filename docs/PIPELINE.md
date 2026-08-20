# Pipelines

## Translation layers

Three layers must not be conflated:

1. **Structural extraction unit** — the smallest adapter-addressable container safe to reconstruct, such as an MQXLIFF `trans-unit`, DOCX paragraph/list item or logical table cell.
2. **Linguistic translation unit** — a bounded semantic unit with controlled placeholders. CAT-provided segmentation is authoritative and is never forced through sentence splitting. DOCX may split long structural units using language-aware sentence boundaries while retaining a deterministic reconstruction map; short headings/list items/cells normally stay whole. Abbreviation dictionaries are profile/language data, with conservative Unicode-boundary fallback.
3. **Model batch** — a cost/transport grouping of independent translation units plus bounded context. It is limited by provider tokens and configured unit/character caps; a very large paragraph/cell is split before batching and no batch becomes canonical structure.

Never translate by physical page, and never turn each DOCX run into a linguistic unit. Tables are ordered by logical cell; empty/merge-continuation cells are coverage records, not model requests. Headings, captions and list items retain a portable structural kind for prompting/QA.

## Translation flow

```mermaid
flowchart TD
 U[Upload artifacts + profile]-->D[Detect, hash, coverage validation]
 D-->E[Chunked extraction manifest + units]
 E-->S[Linguistic segmentation where adapter allows]
 S-->K[Selective approved terms / approved TM]
 K-->B[Fingerprint reuse + bounded batches]
 B-->M[Named provider route]
 M-->P[Schema + placeholder validation]
 P-->Q[Deterministic QA]
 Q--bounded targeted repair-->M
 Q--actionable exception-->R[Ranked review queue]
 R-->Q
 Q--ready-->O[Patch/render new artifact]
 O-->V[Round-trip + final QA]
 V-->X[Deliverable, report, checkpoint]
```

Approved exact TM may bypass a model. Execution-cache reuse is allowed only when source, language, profile/routing/prompt revision, resolved term set, structural kind and protected-token topology fingerprints match. Context-sensitive mismatches are translated independently. Repeated units within a batch may share one request result only under the same rule.

Term/context retrieval is selective: only matches relevant to the batch and bounded adjacent/heading context are sent. The job records estimated input/output tokens and price revision before execution, then actual provider usage/cost where available (otherwise an explicit estimate). UI exposes accumulated actual/estimated cost and unknown-cost attempts.

Phase 7A binds approved terminology to persisted job identities: matching `PROJECT(project_id)` overrides matching `CLIENT(client_id)`, which overrides `GLOBAL`; explicit term domains require an exact job-domain match. Planning snapshots only relevant approved rules into a terminology fingerprint and sorted term IDs. Resume refuses a changed effective snapshot instead of mixing terminology provenance or silently reusing an obsolete result.

Phase 7B classifies conservative punctuation/numeric-only pass-through units before batching and checkpoints their deterministic targets without provider usage. For remaining units it masks strongly evidenced business/legal literals locally, calls the provider with opaque markers, validates/restores the exact marker set, then runs numeric/date and snapshot-consistent mandatory-term QA. QA-rejected candidates never become active results; attempts, usage and findings remain auditable, bounded retry remains workflow-owned, and exhaustion persists `REVIEW_REQUIRED`. A restart skips both durable pass-through and accepted provider results and does not recall a review-blocked batch.

Phase 8 makes Job Glossary preparation mandatory between extraction and translation planning: effective approved TermBase → optional supplied glossary validation → deterministic bounded candidate extraction → precedence/conflict merge → durable revision/XLSX artifact. Only effective APPROVED rows enter `RequiredTerm`; candidates remain review-only. The glossary has separate complete and mandatory fingerprints, and unresolved approved/scope conflicts block request construction.

## Resumable execution algorithm

Phase 3 implements the local deterministic subset at unit granularity: it checkpoints `IN_PROGRESS` attempt start, performs MockTranslator work outside SQLite, then atomically stores target result, attempt completion and `RESULT_DURABLE`. On fresh-process resume, matching durable results are skipped and stale in-flight work is marked unknown/reclaimed. It also verifies/reuses a safely registered rendered artifact, or rerenders it from durable results. This is local execution reuse, not TM admission.

Phase 4 implements persisted deterministic CAT-unit batches, strict structured provider-response validation, route retry/escalation and provider-neutral usage records with MockProvider. Durable batches are skipped on resume; a response received before durable commit remains an honest at-least-once retry boundary.

Phase 5 adds a real ProxyAPI adapter only at the provider boundary. It normalizes remote errors and usage; retry remains owned by this workflow, so no hidden provider retry can duplicate paid work beyond the documented pre-commit window.

For each deterministic batch execution fingerprint:

```text
transaction: create attempt(planned), input digest, route revision, lease
call provider with provider idempotency key when supported
transaction on response: record response/usage digest, append target revisions,
                         run deterministic QA, mark attempt committed
release lease
```

External calls are at-least-once, not exactly-once. A completed fingerprint is reused. A stale `planned` attempt can be safely reclaimed. A stale `in_flight` attempt uses provider status/idempotency lookup when supported; otherwise its result and cost are `unknown` and retry requires the configured duplicate-cost policy. Crash after DB commit resumes from targets without recalling the provider. Crash after target commit but before render reruns deterministic rendering into a new temp artifact, then atomically registers only a validated output. Failed repair attempts never discard a previously received target revision.

Transient transport/rate-limit errors use bounded backoff and `Retry-After`; authentication/schema/capability errors do not loop. The MVP routes are only `bulk_translation`, `hard_retry`, `terminology_research`, and optional `linguistic_qa`. Two corrective bulk attempts and at most one configured hard-route attempt are the default ceiling; then review is required. No automated repair rewrites a human-approved revision.

## Glossary generation

Every input artifact has a processing-manifest row: hash, detected format, adapter version, extraction status, coverage counts, candidate count and failure/reason. Export is blocked if any required input is unprocessed or only partially covered without explicit acknowledgement.

Candidates are normalized/deduplicated and ranked by corpus frequency, cross-file occurrence, domain salience/termhood, abbreviation/definition patterns, translation conflict, novelty against approved knowledge and evidence quality. Profiles set a **target maximum/count**, a minimum evidence threshold and optional diversity rules. The workflow returns the highest-ranked reliable set and reports, for example, “427 reliable terms found; requested target 500”; it never invents filler.

Only candidates above review thresholds enter the terminology queue: novel high-salience/frequent terms, conflicts with approved translations, or candidates with strong external/internal evidence. Known approved terms are normally suppressed; rejected `never_ask_again` fingerprints remain suppressed within their scope/version. Low-value candidates remain analytics/export evidence, not warnings. Review supports batch approve for homogeneous evidence/scope, batch reject, edit-before-approve and reject/never-ask-again. Approval always records actor, scope, evidence and revision.

An XLSX job uses a recognized versioned `TemplateProfile`. First use requires a human column/sheet mapping and validation; later matching uses a deterministic structural fingerprint, never an LLM schema guess.

## Review and delivery

Review is exception-based and ranked: (1) integrity/placeholder blockers, (2) missing content/model/schema failure, (3) terminology conflicts, (4) numbers/units/dates/currency, (5) deterministic language/consistency anomalies, (6) linguistic disagreement/history signals, (7) unknown terms above salience threshold. Identical findings are grouped by rule/evidence fingerprint and shown once with affected count.

Model self-reported confidence is retained only as diagnostic metadata and cannot by itself create, rank down or clear a finding. Quality priority uses deterministic QA, provider/structured-output failures, terminology conflicts, repeat/ensemble disagreement when deliberately run, heuristics and historical human edits. Profile-calibrated thresholds, grouping, sampling and per-rule measured precision control false positives; noisy rules default to audit-only until calibrated.

`BLOCKER` cannot be overridden into a deliverable. An `ERROR` requires repair or an authorized, reasoned exception according to profile. Warnings enter review only when their rule/profile threshold is met. Final validation checks the rendered artifact, manifest coverage and output hash before the artifact is marked deliverable.
