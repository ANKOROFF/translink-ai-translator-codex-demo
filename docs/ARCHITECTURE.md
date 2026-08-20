# Production architecture

## Decision summary

|Decision|Chosen|Alternatives|Why|
|---|---|---|---|
|Runtime|Local Windows modular monolith|desktop shell, local microservices, cloud document SaaS|documents/jobs stay local; one user process and low operational cost|
|Core|Typed artifacts + extraction manifests + portable translation units|file-only, MQXLIFF-only, universal document tree|supports provenance/cross-format workflows without modeling layout|
|Format boundary|Adapters own exact structure and patch copied originals; renderers use adapter state or explicit templates|generic canonical DOM renderer|format fidelity is format-specific|
|First format|Constrained MQXLIFF golden slice, then explicit DOCX Level 1|PDF-first, generic DOCX|best deterministic evidence and risk-first learning|
|Persistence|SQLite per workstation + immutable artifact store|flat files, local PostgreSQL|transactional resume with no local server operations|
|AI|small named routes over provider capability contracts|provider calls in workflows, generalized orchestration framework|replaceable providers without lowest-common-denominator features|
|Knowledge|termbase, TM and execution reuse remain distinct; narrow central approved-knowledge API before four-user production|local-only, Git runtime sync|shared decisions are core value; documents/jobs remain local|
|PDF|reference/triage only; DTP separate|generic PDF rewrite|honest fidelity boundary|

## Principles and scope

Format independence means the first adapter must not prevent a second; it does not mean implementing every format through one tree. Core owns workflow-visible units, controlled placeholders, provenance and state. Adapters own XML/OOXML trees, byte spans, relationships, styles and reconstruction maps. LLMs receive text and controlled tokens only and never rebuild source, XML, IDs, tags or formatting.

MVP output is a reviewed MQXLIFF artifact, a document meeting the explicit DOCX Level 1 contract, or a mapped glossary XLSX. Arbitrary translated PDF, generic DOCX preservation and a CAT-editor replacement are excluded.

## Context and topology

```mermaid
flowchart LR
 U[Translator] --> L[Per-user Windows launcher]
 L --> B[Local modular monolith]
 L --> UI[Browser UI on 127.0.0.1]
 UI --> B
 B --> DB[(SQLite + artifact store)]
 B --> P[Configured AI providers]
 B <--> KC[Local approved-knowledge cache]
 KC <--> K[Small central knowledge API]
```

The central API stores only approved terminology, profile/rule/template metadata and, later, explicitly approved TM. Customer files, jobs, review queues, execution cache and local SQLite never leave the workstation through knowledge sync. The first MQXLIFF walking skeleton does not depend on this service. An isolated technical pilot may run local-only; four-translator production readiness requires the shared service, authentication, backup and offline cache behavior.

No Docker, Redis or broker is required. The local backend owns port selection, binds loopback only and runs as the signed-in user's process; UI never owns credentials.

## Components and dependencies

```mermaid
flowchart LR
 A[Artifact intake]-->I[Adapter inspect/validate]
 I-->E[Chunked extraction manifest + units]
 E-->W[Workflow]
 W-->K[Selective terminology/TM retrieval]
 K-->R[Named model route]
 R-->Q[Deterministic QA]
 Q-->V[Exception review]
 V-->O[Adapter patch or template render]
 O-->F[Round-trip/final validation]
 F-->D[Deliverable + report]
```

- **Artifacts** are immutable blobs with roles and a small set of typed relations; there is no general graph engine.
- **Adapters** detect, inspect, validate, extract, patch/render and round-trip validate. They own all exact format metadata.
- **Core/workflows** own ordered translation units, portable structural kinds, provenance and state, not a universal DOM.
- **Translation** owns linguistic segmentation, batches and controlled placeholder validation.
- **Knowledge** retrieves scoped approved terms and later approved TM; execution-fingerprint reuse is separate.
- **QA/review** ranks actionable exceptions and never silently changes source structure.
- **Persistence** checkpoints chunks, attempts, revisions and artifacts; exactly-once external calls are not claimed.

Dependencies point inward to contracts. Core does not import concrete adapters, providers or UI. The central knowledge API is one narrowly scoped deployment boundary approved in ADR-012, not a decomposition of the local application.

## Profiles, templates and user workflow

`ClientProfile` versions language pair, client/domain scopes, QA policy, adapter options, output/template profile and named model routes. Advanced configuration is secondary. The primary UI is four states: **New Job → Processing → Review exceptions → Result**. Glossary generation is a job type, not a parallel navigation architecture; approved knowledge, reusable template mappings and settings are secondary admin screens.

For XLSX, first use requires a human to map workbook/sheet/header/columns and preservation rules. Validation saves a versioned `TemplateProfile`; known templates are recognized by structural fingerprint and reused. A model never infers a recurring output schema at run time.

## Operational boundaries

- Large inputs are extracted by part/chunk and units are persisted incrementally. Workflows page units from SQLite and retain only bounded batches/context in memory. A 6,820-unit MQXLIFF does not by itself require streaming XML; the adapter selects a normal namespace-aware parser if measured memory is within budget, while preserving original bytes for patching.
- A bounded local worker pool uses leases. External calls are at-least-once; execution fingerprints, provider idempotency/status lookup where available, and durable result checkpoints minimize duplicate cost.
- Original uploads are immutable. Derived work, temp files, deliverables and reports have distinct retention classes and hashes. Rendering always produces a new artifact and final validation occurs before it is offered as deliverable.
- Rare languages use BCP 47 metadata, declared provider support and configurable segmentation. Unknown segmentation falls back to adapter units/conservative Unicode sentence boundaries and raises review requirements; no per-language tokenizer framework is required.

## Decisions retained after adversarial review

The modular monolith, adapter/provider boundaries, MQXLIFF-first risk slice, SQLite local job persistence, terminology/TM separation, deterministic QA, PDF/DTP boundary, no runtime Git, and human approval of reusable knowledge remain correct. Rejected complexity includes a universal DOM, broker/Redis, local PostgreSQL, generic AI orchestration, full CAT UI and custom atomic updater for the first pilot.
