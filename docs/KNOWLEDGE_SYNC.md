# Knowledge sync for four PCs

## Options reviewed

|Option|Benefit|Operational/product cost|Verdict|
|---|---|---|---|
|A: local-only|smallest implementation; fully offline|four divergent termbases; no shared correction loop; manual conflict resolution|acceptable only for the first technical slice or isolated pilot|
|B: distributed Git/signed snapshots|versioned releases and offline read copies|approval is asynchronous/manual; submissions, merges, signing and user identity form a second workflow; stale knowledge is normal|useful for bootstrap/release/export, not operational knowledge sync|
|C: narrow central knowledge API|one authoritative revision, timely sharing, explicit roles/CAS conflicts, simple client cache|hosting, TLS/auth, backup, availability and an extra deployable; approximately two focused implementation milestones plus operations|required before four-translator production MVP|

The earlier choice of B as MVP sync is reversed. Once automatic runtime commits are excluded, making Git invisible does not remove the administrator bottleneck or provide transactional approval. The extra cost of C is material but bounded because documents and jobs remain local and the write rate is tiny.

## MVP service boundary

The service stores only:

- approved/rejected/suppressed terminology revisions and evidence metadata;
- client/domain profile definitions, rule-pack metadata and template-profile metadata/assets;
- approval identities/roles, audit events and monotonically versioned snapshots;
- future explicitly human-approved/trusted TM, behind a separate schema/capability.

It does **not** store customer documents, jobs, local review queues, machine candidates before submission, model prompts/responses, execution cache, cost logs, local SQLite, secrets or large/unapproved TM. Template assets must be reviewed for customer data before central publication.

For four users, a single backed-up service process with a SQLite repository is sufficient for the MVP write rate and follows ADR-012. PostgreSQL is an upgrade triggered by hosting policy, availability/concurrency measurements or broader organization rollout, not a prerequisite disguised as architecture purity. The service needs authenticated HTTPS, per-user approval roles, backup/restore testing and audit retention; these operational decisions are required before shared launch.

## Client protocol and offline behavior

Clients pull an immutable signed/hash-verified snapshot with revision/ETag and record its revision on each job. Approved knowledge is usable offline from that cache. Explicit local approval/submission creates an outbox command with base revision and idempotency key; reconnect sends it once logically. The service compare-and-swaps the affected term revision. A stale/conflicting command is not merged automatically: both scoped variants and evidence return to an approver. Successful commands advance the authoritative revision and appear in subsequent snapshots.

Machine-generated or merely delivered segments are never put in the outbox automatically. Central unavailability does not block local translation with a cached revision, but UI shows staleness; profile policy may forbid new approval or final delivery beyond a maximum cache age.

## Git boundary

Git may hold code, reviewed rules/prompts, non-sensitive template/profile source definitions, approved terminology **release snapshots**, migration/release metadata and signatures. Git may support backup/review of published snapshots behind the service. It never acts as the live runtime database and never contains jobs, customer documents, user-local candidates/reviews, SQLite files, secrets, logs, raw model payloads or large TM. Translators do not need Git credentials or perform commit/push after a translation.
