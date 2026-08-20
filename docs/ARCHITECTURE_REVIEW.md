# Phase 1.5 adversarial architecture review

## Verdict

**APPROVE WITH CHANGES.** The original direction was sound, but it was not safe to freeze: the canonical tree was broader than the workflows require, MQXLIFF/DOCX preservation promises lacked executable boundaries, external-call crash semantics were optimistic, and shared knowledge/review operations were not workable for four translators. The referenced architecture documents now contain the required changes. Implementation may start only with the frozen MQXLIFF walking skeleton; DOCX, external providers and shared knowledge remain gated milestones.

## Critical issues

### C1 — Canonical model was becoming a universal DOM

- **Severity:** CRITICAL
- **Current design:** persisted `Document → DocumentPart → StructuralNode → TranslationUnit`, with formatting hints and a format-neutral ordered tree.
- **Problem:** `DocumentPart`, `StructuralNode` and `TranslationUnit` duplicated containment/order/context. The model invited adapters to encode OOXML/XML layout in core, multiplied IDs/tables/migrations, and still could not honestly represent Word, InDesign or PDF layout. Cross-format output was being used to justify a universal intermediate representation.
- **Recommended change:** replace the tree with an immutable `ExtractionManifest`, ordered chunk-persisted `TranslationUnit`s and opaque adapter state. Keep only coarse portable structural kind, bounded context and provenance in core. Keep exact trees, byte spans, relationships, runs/styles and reconstruction maps in adapters. Supersede ADR-002 with ADR-011.
- **Reason:** MQXLIFF consumes CAT units, DOCX can map several linguistic units back to one paragraph/cell, glossary consumes corpus units, and XLSX consumes explicit records/template mapping. None requires a shared layout tree.

### C2 — MQXLIFF strategy risked harmless-but-massive XML churn

- **Severity:** CRITICAL
- **Current design:** “namespace-aware streaming XML,” patch target nodes, semantic golden tolerance; the actual serializer boundary was unspecified.
- **Problem:** 6,820 units do not prove streaming is needed. Parse-tree serialization can change prefixes, attribute order, empty-element spelling, entities and whitespace across the whole file. Semantic equality may still fail MemoQ/customer acceptance and makes a target-only guarantee difficult to audit. Mixed content and `bpt/ept/ph` cannot be extracted by text concatenation.
- **Recommended change:** secure namespace-aware semantic parse plus an XML lexical span locator; reconstruct validated target inner XML from original inline payloads and patch only existing target content ranges in the original bytes, then fully reparse and validate. First slice does not insert targets or update status. Byte-compare everything outside allowlisted target spans; identity patch is byte-identical. Use iterparse only after measured memory/size threshold.
- **Reason:** this preserves the source package lexically and structurally while still using a real XML parser for correctness. Whole-document serialization is not production output.

### C3 — “Hybrid OOXML patching” was not a production contract

- **Severity:** CRITICAL
- **Current design:** Level 1 mentioned body paragraphs/runs, cells, simple headers/footers/styles; all other features were broadly Level 2 warnings or blockers.
- **Problem:** a DOCX may preserve its ZIP yet silently leave visible text untranslated or corrupt fields/bookmarks/run boundaries. “Warn or block” is not deterministic enough for intake, pricing, QA or tests. Generic preservation was implicitly promised.
- **Recommended change:** adopt the explicit Level 1 matrix in `ADAPTER_SPEC.md`. Surgically patch copied OOXML, translate supported visible text, protect tabs/breaks/bookmarks/hyperlinks, and block tracked changes, visible text boxes/drawing text/alternate content and complex controls/fields that would leave required text untranslated. Test every classification.
- **Reason:** users learn coverage before paying for translation, and unsupported text cannot silently reach delivery. Level 1 makes no generic pagination/layout promise.

### C4 — External-call/restart semantics were under-specified

- **Severity:** CRITICAL
- **Current design:** checkpoint before call, atomically persist result, retry with the same idempotency key, stale leases.
- **Problem:** a provider may not honor idempotency. A crash after response but before DB commit is unknowable and can cause a second billable call. SQLite cannot atomically commit a filesystem output. “Resume” did not specify attempt states, target revision selection, corrupt render handling or unknown costs.
- **Recommended change:** model attempts as `planned → in_flight → response_received/committed` with `failed/unknown`, use completed execution fingerprints, optional provider status/idempotency, append-only target revisions, and explicit duplicate-cost policy. Register artifacts through temp-write/hash/atomic-rename then DB commit; quarantine orphans. Validate before deliverable state.
- **Reason:** exactly-once is impossible at the boundary. Honest at-least-once semantics plus local deduplication are implementable and testable.

## High-priority issues

### H1 — Artifact lifecycle was both too linear and too general

- **Severity:** HIGH
- **Current design:** “source → prepared → CAT → translated → layout → deliverable” plus an artifact graph/parent links.
- **Problem:** the sequence is one observed workflow, not an invariant. One parent cannot express PDF+DOCX, multi-source glossary or template+data output, while a general graph engine is unnecessary.
- **Recommended change:** immutable `Artifact` with role plus a small typed `ArtifactLink` table (`derived_from`, `input_to`, `reference_for`, `template_for`). Validate relations per workflow and only make `derived_from` acyclic.
- **Reason:** covers all named cases without graph traversal infrastructure or forcing every artifact through every role.

### H2 — Segmentation and placeholder topology were not executable

- **Severity:** HIGH
- **Current design:** structural nodes split into semantic units; protected placeholder sequence/parity.
- **Problem:** run-level over-segmentation, giant paragraph batches and accidental CAT re-segmentation remained possible. Parity alone cannot detect duplicate occurrence ambiguity, broken nesting or illegal reorder.
- **Recommended change:** separate structural extraction units, linguistic units and transport batches. CAT units remain authoritative; DOCX may sentence-split with reconstruction spans. Give every protected occurrence a unique ID plus kind/pair/topology; missing/extra/duplicate/hallucinated/illegal order or nesting is a blocker.
- **Reason:** produces usable LLM context without losing deterministic reconstruction.

### H3 — TM admission was either starvation or pollution

- **Severity:** HIGH
- **Current design:** only approved pairs enter future TM, but no practical meaning of approval/delivery was defined.
- **Problem:** auto-admitting 6,000 unseen segments pollutes shared TM; requiring individual inspection means TM never grows.
- **Recommended change:** record `machine_generated`, `delivered`, `human_edited`, `human_approved`, `trusted_import`. Only the last two support exact bypass. Delivery can support project-local, visibly attributed context but is not approval. Offer explicit scoped batch approval with sampling/audit.
- **Reason:** retains human control while allowing economically viable knowledge growth.

### H4 — Terminology review could become the product bottleneck

- **Severity:** HIGH
- **Current design:** candidates/research tasks enter human review; target count is a profile parameter.
- **Problem:** hundreds of low-value candidates or one warning per unknown occurrence would overwhelm users; rejection had no durable suppression semantics.
- **Recommended change:** queue only candidates meeting evidence plus salience/frequency/novelty/conflict thresholds; suppress known terms; group occurrences; support homogeneous batch approve/reject, edit and scoped `never ask again`. Treat desired count as target/ceiling above a minimum evidence threshold and report shortfall honestly.
- **Reason:** exception review remains smaller than the translation work it saves.

### H5 — Git-backed snapshots were not a viable live correction loop

- **Severity:** HIGH
- **Current design:** B (administrator-produced Git-backed/signed snapshots) for MVP, C (central API/PostgreSQL) later.
- **Problem:** hiding Git from translators does not remove manual submission, merge, signing and stale-release delay. Four people cannot accumulate shared corrections promptly; the administrator becomes a synchronization service.
- **Recommended change:** local-only is sufficient for M1–M3/isolated pilot; require a narrow authenticated central approved-knowledge API before four-user production. Keep documents/jobs local and an offline snapshot/outbox. For four low-write users, backed-up server SQLite is sufficient initially; PostgreSQL is an operational upgrade. Git retains reviewed release assets/snapshots only. ADR-012 records the exception.
- **Reason:** the central API adds hosting/auth/backup and roughly two focused milestones, but directly protects the product's shared-knowledge value and is simpler than a disguised Git workflow.

### H6 — Review priority and “confidence” were poorly calibrated

- **Severity:** HIGH
- **Current design:** linguistic/low-confidence review alongside deterministic findings; provider response required a confidence value.
- **Problem:** LLM self-reported confidence is not a calibrated probability and can produce thousands of low-value warnings. Blockers could apparently be overridden under a general role rule.
- **Recommended change:** never override integrity/coverage/placeholder blockers. Rank deterministic failures first, group duplicates, calibrate per-rule precision, and demote noisy rules to audit-only. Treat model confidence as optional diagnostics; quality signals come from deterministic QA, failures, terminology conflicts, deliberate disagreement, heuristics and human edit history.
- **Reason:** review volume and false-positive rate, not warning count, determine usability.

### H7 — Provider abstraction was too broad and too weak simultaneously

- **Severity:** HIGH
- **Current design:** one `AIProvider` with translate/evaluate/embed/research and a generic router.
- **Problem:** unused capabilities invite framework work, while a lowest-common-denominator interface can hide structured output, search, batching, usage and rate-limit differences behind ProxyAPI.
- **Recommended change:** one narrow structured translation operation with rich capability descriptor; separate optional research/linguistic/status interfaces. Use only bulk, hard-retry, terminology-research and optional linguistic-QA routes. Normalize errors/usage but retain optional features.
- **Reason:** provider replacement remains possible without designing 30 hypothetical capabilities.

### H8 — Cost controls did not cover paid retries

- **Severity:** HIGH
- **Current design:** context fingerprint reuse and a usage/cost execution record.
- **Problem:** missing price revision, unknown usage, partial success and the crash uncertainty could make cost inaccurate or repeat completed work.
- **Recommended change:** estimate before call, record price/prompt/route revisions, persist each returned target and actual usage atomically, expose estimated/actual/unknown totals, reuse only complete fingerprints, and never discard successful batch output because another unit/retry failed.
- **Reason:** cost becomes auditable and restarts do not routinely repay for work.

### H9 — Storage/large-document behavior lacked an operational policy

- **Severity:** HIGH
- **Current design:** content-addressed artifacts and configurable retention; large documents use bounded batches.
- **Problem:** physical paths, temp-to-DB atomicity, garbage collection, default retention and memory duplication were unspecified. A 1,000-page document could exist as source tree, canonical tree, DB text and Python graph simultaneously.
- **Recommended change:** define physical stores and two-phase artifact registration, quarantine GC, retention defaults/pinning, external-export exclusion and backup manifest. Persist unit chunks, page them, store no canonical document tree and process OOXML parts incrementally. Benchmark MQXLIFF parser memory instead of mandatory streaming.
- **Reason:** prevents corrupt references, unbounded disk/RAM and unsafe cleanup.

### H10 — Template/glossary coverage was not provable

- **Severity:** HIGH
- **Current design:** template profile declares mapping; glossary desired count is a parameter.
- **Problem:** it was unclear who creates mappings, how known templates are recognized, whether every input file was processed, and whether the model would fill a requested quota.
- **Recommended change:** first-time human mapping → validated versioned `TemplateProfile` → deterministic structural fingerprint reuse. Store a per-file processing manifest and block incomplete required inputs. Rank candidates above evidence threshold and report reliable shortfall.
- **Reason:** exact client XLSX schema and corpus completeness become auditable without LLM layout guesses.

### H11 — Desktop UI/packaging/updater exceeded pilot evidence

- **Severity:** HIGH
- **Current design:** seven top-level UI areas, bundled React recommendation and custom signed atomic updater/rollback.
- **Problem:** this trends toward a small CAT/admin suite, adds frontend/tooling and updater failure modes before the translation slice is proven.
- **Recommended change:** primary four-state UI (New, Processing, Review exceptions, Result), secondary admin screens; PyInstaller one-folder FastAPI plus server-rendered/static frontend; normal user process, not service. Pilot uses one-click verified installer upgrade with DB backup; custom atomic updater is post-pilot.
- **Reason:** users need a reliable workflow, not frontend/update platform engineering.

### H12 — Milestone order generalized before format evidence

- **Severity:** HIGH
- **Current design:** broad core, persistence and adapter framework preceded the full MQXLIFF round-trip.
- **Problem:** abstractions and schema would freeze before a lossless adapter proved what core actually needs.
- **Recommended change:** M1–M3 form the real MQXLIFF → minimal units → MockTranslator → target-only patch → round-trip QA walking skeleton; wrap it in minimal SQLite only afterward. Inspect/classify DOCX before implementing its patcher.
- **Reason:** the riskiest preservation claims shape contracts before infrastructure multiplies them.

## Simplifications

- Removed persisted `Document`, `DocumentPart`, `StructuralNode` and independently addressable `InlineElement` from MVP; retained units, value tokens and adapter state.
- Replaced a general artifact graph/linear lifecycle with typed relations and per-workflow validation.
- Replaced universal AI capability methods with one translation contract plus optional specific extensions and four routes.
- Made streaming conditional on memory evidence rather than architecture doctrine.
- Reduced primary UI to four states and deferred SPA/custom-updater complexity.
- Deferred PostgreSQL, fuzzy/semantic TM, generic DOCX, missing-target MQXLIFF insertion, status mutation and broad format abstractions.

## Correct decisions that should remain unchanged

- Local modular monolith for document/job processing; no broker, Redis, Docker or local microservices.
- SQLite for resumable local workflow state and immutable content-addressed artifacts.
- Adapter-owned format metadata and deterministic source/ID/tag preservation.
- MQXLIFF as the first risk-reduction format, not the permanent product boundary.
- Provider-specific code isolated in `providers/`; secure OS credential storage and redacted audit.
- Termbase, TM and ephemeral execution reuse remain different stores with human-controlled knowledge.
- Deterministic QA and exception-based human review; LLM never rebuilds formats.
- PDF/OCR/layout/DTP remain separate from structural translation.
- Git excludes runtime databases, documents, secrets and large TM.
- No automatic commit/push after translation and no production code in this phase.

## Revised architecture decisions

1. Core is unit-centric; exact document structure is adapter-owned (ADR-011 supersedes ADR-002).
2. Artifact roles are non-linear and connected only by explicit typed links.
3. MQXLIFF output is a lossless original-byte target-span patch followed by full parse/invariant QA.
4. DOCX Level 1 has a closed translate/preserve/warn/block matrix and surgical OOXML renderer.
5. Structural extraction, linguistic segmentation and model batching are separate stages.
6. Protected occurrences have identity, type, pair and topology; structural violations block.
7. External calls are at-least-once with explicit unknown attempts/cost and local completed-fingerprint reuse.
8. Reusable TM requires `human_approved` or explicitly accepted `trusted_import`; delivery is not approval.
9. Four-user production adds a narrow central approved-knowledge authority with offline local cache (ADR-012); local documents/jobs stay local.
10. Quality scores cannot rely on self-reported confidence; review is calibrated and grouped.
11. Pilot packaging/UI/update choices are deliberately simple.

## Revised MVP boundary

Included:

- existing-target MQXLIFF RU→EN (with language metadata extensible via BCP 47), lossless target-only patch, deterministic QA and exception review;
- constrained DOCX Level 1 only after inspection/golden gates;
- provider bulk/hard routes, selective approved terminology, cost/restart audit;
- glossary candidates with per-file coverage, explicit approval and mapped XLSX output;
- local Windows app, SQLite/artifact retention and simple four-state UI;
- narrow central approved-knowledge API and offline cache before four-translator production.

Excluded:

- missing-target/status-changing/generic XLIFF behavior not separately goldened;
- arbitrary DOCX fidelity, pagination guarantee, PDF reconstruction/OCR/DTP;
- CAT editor, mandatory review of every segment, automatic term/TM admission;
- fuzzy/semantic TM, generalized orchestration, broad adapter catalog;
- remote customer documents/jobs, runtime Git sync, local broker/Redis/PostgreSQL;
- custom atomic updater in the commercial pilot.

Rare languages use BCP 47 tags, provider support declaration and conservative segmentation fallback. An unverified language/provider pair must surface capability limits and profile-required human review; the system does not hardcode a tokenizer per language.

## Revised implementation order

1. Raw-data guard and repository baseline.
2. MQXLIFF semantic extraction to minimal units/tokens.
3. Lossless target-span patch and round-trip invariants.
4. MockTranslator, placeholder corruption fixtures and CLI/test walking skeleton.
5. Minimal SQLite checkpoints/artifact store around that proven path.
6. Batch/cost/provider contracts and ProxyAPI adapter.
7. QA ranking, profiles, exception review and four-state local UI.
8. DOCX coverage inspector, then Level 1 surgical adapter only if the corpus/profile passes.
9. Glossary ranking, processing manifests and reusable XLSX template mapping.
10. Central approved-knowledge API/cache/outbox before shared rollout.
11. Signed pilot package/installer upgrade, then exact approved TM/evaluation.

Detailed milestone gates and model allocation are in `IMPLEMENTATION_PLAN.md`. Luna low handles mechanical/repetitive work; Terra medium owns format/transactional risks; Sol medium is reserved for rare post-milestone integrity review.

## Residual risks

- MemoQ may impose undocumented lexical/status expectations beyond well-formed XLIFF; import/export acceptance on the real version remains an external golden gate.
- Reliable XML byte-span location across encodings/entities/namespaces is specialized work; unsupported lexical constructs must block, not fall back to whole serialization.
- DOCX Level 1 may reject many real customer files; corpus inspection must quantify coverage before commercial promise.
- Linguistic sentence segmentation and target-text redistribution across DOCX runs can affect formatting; language/profile rules and goldens are still needed.
- Central service ownership, authentication/roles, URL/TLS, backup operator, region and outage SLA remain business/operations decisions.
- Provider data-processing terms, allowed models/regions, pricing source and rare-language availability are unresolved external constraints.
- Review-rule precision and terminology salience thresholds need pilot measurements; architecture can bound noise but not choose final thresholds from current evidence.
- No real client glossary template/final delivery package exists in Phase 0 evidence; template UX and acceptance require a sample.
- Retention/legal-hold defaults require customer/privacy approval.
- Signed Windows installer reputation/certificate and clean-PC testing can affect pilot schedule.
