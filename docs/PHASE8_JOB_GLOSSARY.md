# Phase 8 — automatic Job Glossary

Every persisted translation job owns a `job_glossaries` row from job creation, even when no glossary is supplied. After source extraction, preparation merges the job's effective approved TermBase, an optional validated canonical Translink TermBase XLSX, and bounded deterministic source candidates. It persists the workspace, occurrences, findings and revision history, then registers an immutable `job_glossary.xlsx` artifact. Job Glossary is a review workspace, not Translation Memory or automatically approved organizational knowledge.

## Sources and precedence

- `TERMBASE_APPROVED` entries are authoritative and remain mandatory under the Phase 7 project/client/global resolver.
- `USER_GLOSSARY` retains the supplied status and provenance. A different approved target at the effective scope creates `JOB_TERM_APPROVED_CONFLICT` rather than overwriting either row. Another project's/client's scoped entry creates `JOB_TERM_SCOPE_CONFLICT`.
- `AUTO_EXTRACTED` and `AUTO_PROPOSED` are always `CANDIDATE`. An approved exact source term absorbs discovered occurrence provenance instead of receiving a competing generated row.
- `MANUAL` records review-service additions/edits. Approval defaults to `JOB_ONLY`; `PROJECT`, `CLIENT` and `GLOBAL` promotion are separate explicit actions that create a versioned TermBase entry.

Only APPROVED job entries are added to the translation resolver. Candidates are advisory and never produce mandatory QA. The complete Job Glossary fingerprint/revision changes for review-workspace changes; the separate mandatory fingerprint changes only for effective APPROVED behavior. Existing batch execution fingerprints therefore remain reusable after candidate-only edits/proposals and are invalidated after approval.

## Deterministic extraction

Default configuration is minimum phrase occurrence `3`, maximum `250` candidates, maximum `4` configured words (the current rule emits two/three-word phrases), maximum `100` characters and maximum `3` representative contexts. The extractor uses Unicode/whitespace normalization only for grouping. It detects bounded uppercase acronyms and repeated content-word phrases; it excludes stopword-edged phrases, punctuation, pure values, protected literals and whole long sentences. No stemming, fuzzy merge, embeddings, vector database or LLM is used.

Occurrence counts are complete and aggregated per source artifact. Each source keeps a representative location/context, so multi-file totals do not require one row per occurrence. Location is an opaque adapter token: MQXLIFF currently supplies unit ID; future adapters may supply paragraph/cell/page-block references without changing the glossary schema. Re-running the same sources upserts stable merge keys and does not duplicate candidates or undo rejected decisions.

Real read-only MQXLIFF evidence (no candidate text persisted in documentation): 6,820 linguistic units produced the configured maximum 250 candidates: 92 acronym candidates and 158 repeated-phrase candidates, occurrence range 1–118. Extraction took approximately 0.48 seconds; full MQXLIFF extraction, glossary persistence and XLSX publication took approximately 3.55 seconds on the development VPS. No effective TermBase was seeded for that isolated measurement, so TermBase matches were zero. Hitting the cap is an explicit review-quality signal; thresholds need client/domain calibration rather than raising the cap blindly.

## Proposal boundary and approval safety

`GlossaryProposalProvider` accepts provider-neutral candidate IDs, terms, language pair, domain, bounded contexts and relevant approved pairs. `MockGlossaryProposalProvider` proves the offline path. Strict response identity/cardinality is required; proposals with empty targets are rejected. Accepted model proposals update the workspace as `AUTO_PROPOSED/CANDIDATE` only.

A future private proposal smoke fails closed unless both `ALLOW_PRIVATE_GLOSSARY_SMOKE=1` and `PROXYAPI_API_KEY` exist and the request contains 1–20 candidates. Phase 8 did not call a network provider.

## XLSX review loop

The user-facing sheet is `Job Glossary` with deterministic columns:

`term_id, source_term, target_term, source_language, target_language, status, origin, scope, domain, occurrences, source_file, source_location, source_context, confidence, reason, notes`.

Export preserves durable term IDs and provenance. Reviewed import requires the complete schema and exact durable ID set, forbids source-term mutation, validates status/scope and rejects an APPROVED empty target before opening the update transaction. It updates target/status/scope/notes with `USER_IMPORT` history and republishes the artifact. It does not promote entries to shared TermBase; promotion remains explicit.

The optional supplied glossary still uses the canonical Translink TermBase XLSX documented in Phase 7. No audited customer workbook has been confirmed as a glossary schema, and unrelated production/project trackers must not be reinterpreted as glossaries.

## Persistence and restart

SQLite schema v6 adds `job_glossaries`, `job_glossary_terms`, aggregated `job_glossary_occurrences`, append-oriented `job_glossary_history` and deterministic `job_glossary_findings`. A fresh runtime reads the same entries, provenance, decisions, revision and artifact link. Preparation is idempotent for an unchanged source set. The current job workflow has one primary source artifact; the service already accepts multiple source artifacts and aggregates their occurrence provenance. A future add-document command must pass the complete/new source set through this service; no UI is implemented yet.

## Known limitations

Candidate extraction is deliberately language-light and precision-oriented; it does not perform noun-phrase parsing or terminology research. The 250-candidate cap was reached on the bank corpus, so human sampling/calibration is required. Client-specific glossary XLSX mappings, shared-service synchronization, proposal-provider network execution and multi-file intake UI remain later work.

