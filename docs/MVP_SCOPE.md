# MVP scope recommendation (revised Phase 1.5)

## MUST for first implementation slice

- One test/CLI-only RU→EN MQXLIFF path with existing targets: secure namespace-aware extraction, CAT-segment-preserving units, deterministic MockTranslator, original-byte target-content patch and round-trip QA.
- Byte identity outside allowlisted target spans; source, IDs/GUIDs, namespaces/attributes and inline occurrence topology invariant. No source/status mutation and no LLM/network/UI/SQLite in this walking skeleton.
- Approved derived fixtures only; `samples/raw/` remains immutable.

## MUST for local commercial pilot

- Resume-safe SQLite jobs/artifact retention, bounded paid batches, actual/estimated/unknown cost audit and ProxyAPI through the narrow provider contract.
- Exception-ranked review and a four-state local Windows workflow.
- Explicit terminology lifecycle; machine/delivered segments do not become approved termbase/TM.
- Glossary per-file processing manifest and validated reusable XLSX `TemplateProfile` when a client template is supplied.
- Constrained DOCX only if the file passes the exact Level 1 intake contract and goldens.

## MUST before four-translator production

- Authenticated backed-up central approved-knowledge API with local offline snapshot/outbox and conflict handling. Documents, jobs and runtime SQLite remain local.
- Signed Windows installer, verified one-click installer upgrades, approved provider/security/retention policy and named knowledge approvers.

## Explicitly out of MVP

- Missing-target/status-changing MQXLIFF behavior unless separately goldened; arbitrary PDF reconstruction/OCR/DTP; generic DOCX/layout fidelity; full CAT editor; automatic terminology/TM approval; fuzzy/semantic TM; broad format framework; generalized AI orchestration; runtime Git sync; custom atomic updater.

The primary golden remains Phase 0's Pikh­ta `АК_eng.mqxliff` (6,820 units). DOCX, rare-language and glossary-template fixtures are added only as approved derived fixtures with their own contract and acceptance evidence.
