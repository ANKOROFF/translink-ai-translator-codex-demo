# Test and evaluation strategy

Unit tests cover fingerprints/state, artifact-link workflow rules, linguistic segmentation, placeholder occurrence/topology validation, QA grouping/ranking, profile resolution, cost accounting and terminology/TM admission. Contract tests verify each adapter/provider implementation. Provider tests use deterministic mocks and recorded/redacted protocol fixtures; end-to-end tests never require a paid provider.

## Format goldens

The first golden uses the immutable raw MQXLIFF sample by read-only path; tests may create approved derived output fixtures elsewhere. The first slice is `inspect → parse existing targets → minimal units → MockTranslator → target-inner-content byte patch → parse/round-trip QA`. Assert 6,820-unit baseline from Phase 0, ordered IDs/GUIDs, source mixed-content hashes and inline occurrence/topology. Identity patch must be byte-identical. Translation patch must be byte-identical outside recorded target inner-content spans and semantically valid inside them; whole-document serializer normalization is not an allowed excuse.

Fixtures cover mixed XML content, namespaces declared at different scopes, attributes/order, entities/escaping, `bpt/ept/ph`, nested/duplicate/self-closing placeholders and every deleted/duplicated/hallucinated/reordered failure. Missing-target input remains an explicit unsupported/blocker fixture until insertion is separately implemented and goldened.

DOCX contract/golden tests copy the original package and assert untouched ZIP members byte-identical plus semantic invariants for patched XML parts. Fixtures cover every row of the Level 1 matrix: paragraphs/runs/whitespace, tabs/breaks, hyperlinks, bookmarks, simple notes/headers/footers, merged tables, fields, text boxes/drawing text, alternate content, tracked changes and content controls. Unsupported visible content must block rather than disappear.

## Persistence and scale

Fault-injection integration tests stop execution: before dispatch, while call outcome is unknown, after response commit, between artifact rename/DB registration, during render and before final validation. Verify stale-lease recovery, no overwrite of completed targets, unknown-cost reporting, orphan quarantine, corrupt-output non-delivery and schema migration restore. Knowledge-sync tests cover offline cache, outbox idempotency, stale CAS conflict and authorization.

Scale fixtures use tens of thousands of synthetic/approved derived units and a large DOCX package without modifying `samples/raw/`. Record peak RSS and demonstrate bounded unit paging/model batches; set the actual memory acceptance budget from target pilot PCs before enabling the adapter. Do not require streaming merely by unit count.

Glossary tests verify per-file processing manifests, partial-input blocking, ranking thresholds, target count as a ceiling/goal rather than quota, suppression and batch approval audit. XLSX tests verify first-time mapping validation, template fingerprint reuse, styles/formulas/merged cells/validations and coverage.

Evaluation measures deterministic integrity, terminology/numeric compliance, missing content, semantic/consistency errors, human edit distance, queue precision/volume, latency/cost and the primary product metric: human post-editing time per 1,000 source words. A route/model changes only after a fixed-profile benchmark; self-reported model confidence is not an evaluation ground truth.
