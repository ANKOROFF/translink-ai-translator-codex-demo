# Implementation plan

## First walking skeleton (design frozen)

Implement one CLI/test-only vertical slice with no SQLite, ProxyAPI or UI:

```text
real immutable MQXLIFF
→ detect/inspect + secure namespace-aware parse
→ ordered minimal TranslationUnits from trans-unit/source/target mixed content, including absent/empty targets
→ unique protected bpt/ept/ph occurrences
→ deterministic MockTranslator that changes text only and echoes tokens
→ lossless target-only patch/creation in a copied artifact
→ full XML reparse + source/ID/GUID/token/non-target-byte invariants
→ derived output + machine-readable QA report
```

The slice does not update MemoQ status, re-segment CAT units, serialize the whole XML tree, call a network model or mutate `samples/raw/`. It supports a minimum XLIFF target lifecycle: populated target inner patch, explicit empty target, self-closing target expansion and missing-target insertion immediately after source. Exit requires identity byte equality; mock translation differences only inside allowlisted target mutations; all placeholder corruption fixtures block. Real MemoQ import compatibility for newly inserted targets remains a later empirical gate.

## Revised milestones

|ID|Goal / dependency|Exit criteria|Primary Codex model|
|---|---|---|---|
|M0 — COMPLETE (Phase 2)|Repository/tooling baseline and immutable-raw guard|`pytest`/`ruff` commands, derived fixture location and raw hash guard are implemented|Luna low|
|M1 — COMPLETE (Phase 2)|MQXLIFF inspect/extract + minimal unit/token value objects|real golden counts/order/source mixed-content hashes; no generic document tree|Terra medium|
|M2 — COMPLETE (Phase 2.1)|Lossless target lifecycle patcher + round-trip validator; M1|identity byte-equal; non-target bytes invariant; populated/empty/self-closing/missing target contracts pass|Terra medium|
|M3 — COMPLETE (Phase 2.1)|MockTranslator workflow, placeholder/QA failure fixtures and CLI/test harness; M2|walking skeleton passes on real golden and public synthetic lifecycle fixtures|Luna low implementation, Sol medium review only|
|M4 — COMPLETE (Phase 3)|Minimal SQLite job/unit/attempt checkpoints and artifact store around the proven slice; M3|fresh-runtime restart, pre/post-commit crash, file/DB boundary and output-loss fault tests pass|Terra medium|
|M5 — COMPLETE (Phase 4)|Bounded batching, execution fingerprints, cost ledger and provider/route contracts with MockProvider; M4|persisted batch/retry/escalation/usage/crash tests and real golden smoke pass|Terra medium|
|M6 — COMPLETE (Phase 5/6)|ProxyAPI translation adapter, controlled synthetic smoke and benchmark harness; M5|offline capability/error/usage/redaction tests and controlled synthetic connectivity smoke pass|Terra medium|
|M7 — COMPLETE (Phase 7)|Persisted approved terminology, protected literals, deterministic production QA and review outcome; M4/M5|scope-aware provenance, XLSX review I/O, pass-through, marker/numeric/term QA and persisted happy/failure workflows pass|Terra medium; Luna low for repetitive rules/tests|
|M8 — DELIVERY MVP|Local FastAPI/static Russian browser UI, conversations, settings, task confirmation, output publication and portable launcher; M7|New → Processing → Review → Result offline E2E with MockProvider, local workspace and persisted history|Luna low, Terra medium for concurrency/debugging|
|M9 — DELIVERY MVP|Pragmatic DOCX/XLSX/TXT/CSV/PDF-text intake and output adapters; M8|DOCX/XLSX/CSV/TXT offline E2E paths preserve their declared structures; PDF truthfully outputs DOCX|Terra medium|
|M11 — PARTIAL COMPLETE (Phase 8)|Mandatory per-job glossary, deterministic candidate lifecycle and reviewable XLSX; template mapping remains later|every job owns durable merged glossary; bounded extraction, proposal safety, review import, provenance/restart and explicit promotion tests pass|Terra medium; Luna low for boilerplate/tests/docs|
|M12|Central approved-knowledge API, local snapshot/outbox and approval UX; M7/M11|auth roles, backup/restore, offline cache, idempotent submission and CAS conflict tests|Terra medium|
|M13|Signed PyInstaller one-folder pilot package and installer-upgrade flow; M8 plus required workflows|clean-PC install/start/upgrade/backup recovery test; no Python/Node/Git|Terra medium; Luna low for packaging docs/checklists|
|M14|Exact approved/trusted TM and evaluation harness after approval workflow is proven|admission policy, exact bypass provenance and reproducible benchmark|Terra medium|

M1–M3 deliberately precede broad persistence/framework work so format evidence shapes the contracts. M9 inspection precedes the DOCX patcher so unsupported content can stop the milestone rather than expanding scope silently. The central service is not needed for the walking skeleton, but M12 is a gate for a four-translator production MVP. Custom atomic update, fuzzy/semantic TM, broader adapters, OCR/PDF/DTP and generalized AI orchestration remain later work.

**Delivery next action: build the portable Windows package on a Windows machine and execute the clean-user-directory acceptance checklist in `docs/MVP_WINDOWS_BUILD.md`.** Do not run a broad paid translation as part of packaging verification.

Use Luna low for mechanical scaffolding, repetitive tests, docs and straightforward UI/packaging work. Use Terra low/medium for normal implementation and Terra medium for parsers, transactional behavior and debugging. Reserve Sol medium for rare post-milestone review of lossless MQXLIFF and DOCX integrity or an unresolved high-risk failure; do not assign it to routine coding or every “critical” milestone.
