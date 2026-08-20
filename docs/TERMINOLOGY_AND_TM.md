# Terminology, TM and execution reuse

## Termbase

A `TermRevision` is scoped by language pair and optional project, client or domain, with global as the broadest scope. It records preferred/forbidden/do-not-translate behavior, abbreviation/case/matching policy, evidence, provenance and decision actor. Lifecycle is `candidate → in_review → approved | rejected | suppressed | retired`; machine/research output creates only a candidate. `suppressed` supports scoped “never ask again.” Approval, batch or individual, is always an explicit human command that creates an immutable revision.

Resolution uses only active approved revisions whose actual scope identity matches the persisted job: project ID > client ID > global. Domain is a conservative filter within those scopes: a domain-specific term requires the identical job domain, while a domain-neutral term remains eligible. Suggested/research candidates never participate in enforcement. Equal-priority conflicting preferred revisions create one grouped review exception and no arbitrary winner.

The Phase 7 local implementation snapshots only relevant effective rules into each persisted batch (`terminology_fingerprint`, sorted term IDs, prompt revision). Post-provider enforcement uses that same snapshot, not a newly resolved glossary. A missing mandatory exact target is blocking; the candidate is not activated and the workflow enters bounded retry then `REVIEW_REQUIRED`. Protected business literals are a separate source-derived marker contract and are never promoted to termbase knowledge.

Candidate review is deliberately filtered. Frequency alone is insufficient: queue eligibility combines minimum corpus evidence with domain salience/termhood, novelty, conflict and evidence quality. Existing known terms and low-salience one-offs are suppressed by default. Batch approval is allowed only when scope, target language, evidence class and proposed action are homogeneous; every resulting revision still records the human batch decision.

Phase 8 adds a durable per-job glossary workspace for every translation job. It merges effective TermBase rules, optional supplied canonical glossary rows and bounded source-derived candidates while retaining separate origins and occurrence provenance. Generated/proposed entries remain candidates. Approval defaults to job-only; promotion into project/client/global TermBase is an explicit audited action. Job Glossary revision is distinct from the mandatory terminology fingerprint so advisory candidate churn cannot invalidate paid translation work.

## Segment lifecycle and TM admission

Target-revision provenance is one of:

- `machine_generated`: model/cache output not accepted for delivery;
- `delivered`: passed workflow QA and was included in a delivered artifact, but not inspected/approved as reusable knowledge;
- `human_edited`: changed by a human, not automatically reusable;
- `human_approved`: explicitly approved for reuse, individually or through a clearly scoped batch action;
- `trusted_import`: imported from an authoritative bilingual asset and explicitly accepted with provenance.

If 6,000 normal segments are delivered without review, they **do not enter shared TM**. Delivery acceptance is not silently converted into knowledge approval. The product may offer a separate batch “approve selected delivered segments for TM” action with sampling, scope and audit; absence of that action leaves them delivered only.

|Provenance|Exact reuse that bypasses model|Context suggestion|Analytics/evaluation|
|---|---|---|---|
|machine_generated|no|only within the same resumable execution via execution cache, not TM|yes|
|delivered|no|project-local suggestion with visible provenance; never a required target|yes|
|human_edited|no until explicit approval|project/client context suggestion|yes|
|human_approved|yes when exact fingerprint/scope/placeholder policy match|yes|yes|
|trusted_import|yes when import policy and exact match allow|yes|yes|

`TMEntry` is an approved/trusted whole source-target unit with normalized and exact fingerprints, language, scope, placeholder topology, quality/provenance and decision/import revision. Post-MVP begins with exact and conservative normalized-exact matching. Fuzzy/semantic retrieval requires evaluated thresholds and user-visible provenance. A termbase constrains lexical choices; TM reuses unit translations; the execution cache deduplicates identical paid work under a complete context fingerprint. None substitutes for another.
