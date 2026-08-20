# Data model

## Canonical boundary

The MVP canonical model is an ordered, chunk-persisted collection of `TranslationUnit`s plus provenance. It is deliberately **not** a universal document tree. Word layout, OOXML parts/runs, XLIFF element trees, XML byte spans and spreadsheet cells remain in versioned adapter state.

`Document`, `DocumentPart` and `StructuralNode` are not separate persisted core entities in MVP. Their previous responsibilities duplicated containment and encouraged a cross-format DOM. An adapter instead emits an `ExtractionManifest` (adapter/version/options, ordered unit IDs, source hashes, coverage statistics and opaque adapter-state reference). Each unit carries only portable workflow context: `structural_kind` (for example heading, paragraph, list item, table cell or CAT segment), document order, optional parent/heading context keys and a source-location token opaque to core. An adapter may use any richer private tree while extracting/rendering.

This is sufficient for MQXLIFF, constrained DOCX, glossary generation and cross-format template output: workflows consume units and provenance; renderers consume their own adapter state or an explicit template mapping. Cross-format output does not imply that core can reproduce source layout.

## Core entities

|Entity|Ownership / key fields|Mutable policy|
|---|---|---|
|Job|workflow kind, profile revision, state, correlation ID|state transitions only; append event|
|Artifact|role, format, blob hash, size, retention class|blob immutable; new content is a new artifact|
|ArtifactLink|typed `from/to` relation such as `derived_from`, `input_to`, `reference_for`, `template_for`|immutable; no general graph query engine|
|ExtractionManifest|artifact, adapter/version/options, unit order, coverage/counts, adapter-state hash|immutable; re-extract to replace|
|TranslationUnit|stable internal ID, external ID, source token sequence, structural kind/order/context keys, source-location token, fingerprints|source, tokens and identity immutable|
|InlineToken|value object: text or protected placeholder ID/kind/pair/topology|stored with unit; parity/topology checked|
|TargetRevision|unit, origin/lifecycle, target tokens, execution/actor and QA provenance|append-only; one transaction selects current revision|
|TermRevision|scoped term, lifecycle, evidence and human decision|approved revision immutable; supersede, never overwrite|
|TMEntry (post-MVP)|approved/trusted source-target pair + scope|append/versioned|
|QAFinding|rule, severity, subject, evidence, ranking features, disposition|append decisions; deterministic de-dup key|
|ReviewDecision|actor, action, before/after, reason|immutable audit record|
|ModelExecution|execution fingerprint, attempt state, provider/model, usage/cost, result digest|append attempt events; content redacted by policy|

`InlineToken` need not be an independently addressable database row. A protected token has a unique occurrence ID even when two occurrences reference the same original tag; pair ID and nesting/topology are separate fields. Adapter payload is referenced, not exposed to a model.

## Artifact relations and roles

Artifact roles describe what a file is, not a mandatory linear lifecycle: `source`, `editable_source`, `reference`, `prepared`, `cat`, `translated`, `layout`, `template`, `deliverable`, `report`. `parent_artifact_id` alone is insufficient because several sources can produce one glossary and a template plus canonical data can produce one XLSX. A small typed link table covers these cases without a graph framework:

- source PDF `reference_for` editable DOCX;
- every source document `input_to` one glossary artifact;
- one CAT artifact `input_to` several output/report artifacts;
- template `template_for` an XLSX deliverable, while extracted units also link `input_to` it;
- a normal revision/output uses `derived_from` where a single direct parent is meaningful.

Cycles are rejected for `derived_from`; other link types are validated by explicit workflow rules. No many-to-many relation is introduced unless the workflow actually records it.

## Translation unit and segmentation

A structural extraction unit is the adapter-owned addressable container (MQXLIFF `trans-unit`, DOCX paragraph/list item/cell block). A linguistic `TranslationUnit` is the bounded semantic text sent and reviewed as one item. One DOCX structural unit may yield multiple linguistic units; its adapter state records deterministic reconstruction spans. CAT-provided units are not re-segmented. A model batch is only a transport/context grouping of multiple linguistic units and is never persisted as document structure.

Each unit contains: UUIDv7 internal ID; external ID if present; language pair; source tokens; structural kind and order; bounded context references; immutable source and context fingerprints; current target revision; QA state; knowledge matches and provenance. Workflow state is `pending → translated → qa_failed|review_required|ready → rendered`; `human_approved` is target-revision provenance, not an automatic consequence of render or delivery.

## State, transactions and external calls

Job state is `draft → validating → extracting → processing → review_required|rendering → completed`, with terminal `failed` and `cancelled`. A failure records whether resume is safe; it does not erase the last checkpoint. Validated input, each extraction chunk, each model result, target revision/QA set, rendered artifact and final validation are durable transitions.

External exactly-once execution is impossible. Each attempt progresses `planned → in_flight → response_received → committed` (or `failed/unknown`). The completed local execution fingerprint can be reused without another call. After a crash while `in_flight`, use provider idempotency/status lookup when available; otherwise mark cost/outcome `unknown` and require policy-driven retry, which may bill twice. A response and its target revisions are committed transactionally when received; no retry overwrites a completed revision.
