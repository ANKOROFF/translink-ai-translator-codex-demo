# Architecture inputs (not an implementation)

## Observed abstractions and invariants

* Artifact roles differ: customer source, preparation artifact, CAT bilingual representation, translated working file, layout source/reference and final deliverable. They must be explicit entities, not inferred solely from extension/name.
* A canonical segment needs immutable artifact/version identity; source text; target text; segment ID; inline tags/placeholders; language pair; status; provenance; QA findings; and source-location pointer. Preserve source, identifiers and tags byte/structure-safely where the adapter requires it.
* Job processing must be chunked, restartable, resumable and idempotent; artifacts and manifests require content hashes.

## Adapter boundaries

Adapters should independently: inspect/validate; extract canonical segments; apply target patches; render/export; and perform round-trip integrity checks. MQXLIFF is the first observed strong candidate. DOCX, PDF/OCR, XLSX and DTP require separate adapters; PDF rendering is not translation.

## Knowledge, QA and providers

Glossary: import customer schemas via mappings; retain source metadata and lifecycle (`temporary`, `suggested`, `approved`, `rejected`); separate monolingual/bilingual modes; template-driven XLSX export. Future TM must store approved source-target segments separately from terminology and never ingest arbitrary model output as approved.

QA categories: source/ID/tag invariants; numeric/date/unit and placeholder parity; terminology compliance; language/empty-target anomalies; formatting/adapter warnings; provider/human provenance. Deterministic checks run before/after model work.

The future provider interface needs capability metadata, model/version, request/response audit links, retry/rate-limit behavior, token/cost tracking and no provider-specific business rules. No provider integration is part of Phase 0.

## Persistence and Windows constraints

Persist job/artifact hashes, adapter version, segment/review state, glossary version and user approval history. Design for safe retry and immutable original uploads. Windows deployment must hide Python/terminal, support simple update and locally accessible UI, but central-vs-local data ownership/security remains unresolved; do not choose it before the blocking questions are answered.
