# Adapter specification

## Contract and ownership

```text
detect(bytes, filename) -> Detection
inspect(artifact) -> InspectionReport
validate_input(artifact, profile) -> Findings
extract_chunks(artifact, options) -> ExtractionManifest + UnitChunks + AdapterStateRef
render_or_patch(units, adapter_state|template, output_profile) -> DerivedArtifact
validate_round_trip(input, output, manifest, tolerance) -> Findings
```

Capabilities declare formats/versions, extraction level, structural kinds, target modes (`same_format_patch`, `template_render`, `cross_format`), immutable fields and unsupported-content rules. Detection uses signature/container inspection, not extension. `AdapterState` is versioned, content-addressed and opaque to core; it holds exact structure/reconstruction locations. Extraction may be chunked. Rendering copies an immutable original/template and changes only allowlisted locations.

An adapter is not enabled until detect/inspect/validate/extract/render/round-trip validation contract tests and a representative golden regression pass. Unsupported visible content blocks delivery unless an explicit output profile defines an honest partial-output mode; warning alone is not permission to omit text.

## Controlled placeholders

The mapping is deterministic:

```text
adapter inline structure
  -> unique occurrence tokens with kind/pair/topology and opaque payload reference
  -> model-safe placeholders
  -> strict returned-token validation
  -> adapter reconstruction from original payloads
```

Duplicate original tags still receive distinct occurrence IDs. Paired tokens carry a pair ID; nested pairs carry their allowed topology; self-closing tokens are typed separately. The response must contain each required occurrence exactly once, no unknown occurrence, and the adapter-allowed pair topology/order. MQXLIFF permits legal XLIFF crossing `bpt`/`ept` pairs, so its topology is the exact original occurrence sequence plus matched pair IDs, not a generic XML nesting stack. Deleted, duplicated, hallucinated, unmatched or reordered protected occurrences are `BLOCKER`. Reordering is permitted only for a placeholder kind whose adapter contract explicitly declares it movable; MQXLIFF and DOCX Level 1 declare none movable. Text may move around protected tokens only while the token sequence/topology remains valid. The model never returns raw XML/OOXML.

## MQXLIFF production strategy

The observed 6,820 units do not justify streaming by themselves. Use a secure, namespace-aware XLIFF 1.2 parser with MemoQ extensions for semantic extraction and validation; select iterparse/chunking only after a memory benchmark or for inputs above a configured size threshold. Parsing correctly handles mixed `source`/`target` content and `bpt`/`ept`/`ph`; `.text` concatenation is forbidden.

Production rendering uses a **hybrid lossless target patch**:

1. Retain the exact immutable original bytes, encoding/declaration and hash.
2. During extraction, a namespace-aware lexical locator records each direct `source` and `target` location and binds it to parsed `trans-unit` ID/GUID. This is XML tokenization, not regex replacement.
3. Reconstruct validated target mixed content from escaped translated text plus original inline payloads. Existing explicit targets patch only inner content; self-closing targets expand in place with unchanged attributes; a missing target may be inserted immediately after its direct `source` as the smallest XLIFF-namespace element. All other bytes are preserved. Missing-target insertion is synthetic-contract coverage only until a real untranslated MemoQ export has passed import validation.
4. Do not change CAT status/attributes in the first slice. Internal lifecycle (`absent`, `empty`, `machine_candidate`, `human_edited`, `approved`) is distinct from XML status. The only implemented external policy is explicit `PRESERVE`; later status changes require a separately tested allowlist and workflow action.
5. Parse the produced document again and run invariant validation before delivery.

Whole-document tree serialization is not the production renderer: namespace prefixes, attribute order, empty-element style, entity spelling and whitespace can churn despite equivalent XML. It may be used only in diagnostics or for a future explicitly normalized output mode. The initial contract supports MQXLIFF with existing `target` elements; safe insertion of missing targets is a later golden-tested capability, not an implicit fallback.

Golden assertions have two layers. Byte comparison requires every range outside allowlisted target mutations to be identical: target inner content, a self-closing target expanded in place, or a new target immediately after `source`. Semantic comparison requires unit count/order, source canonical mixed-content hash, IDs, `mq:segmentguid`, namespaces/attributes, inline occurrence sequence/topology and selected MemoQ metadata to match. Exact whole-file equality is expected only for identity patch.

## DOCX Level 1 production contract

Level 1 patches copied OOXML parts surgically; it never rebuilds a document with `python-docx`. Extraction groups text at paragraph/list-item/table-cell level, may linguistically split it, and records how translated tokens map back to the original `w:t`/inline boundaries. Patching may redistribute translated text across existing text nodes by a deterministic formatting policy, but it preserves run properties, relationships and all non-text markup. Untouched ZIP members remain byte-identical; patched XML parts are semantically and structurally compared.

|OOXML content|Level 1 behavior|
|---|---|
|ordinary body paragraphs, list items and `w:t` across runs|translate; preserve paragraph/run properties and whitespace semantics|
|tabs and line/page breaks|translate surrounding text; protect as non-movable placeholders|
|tables and merged cells|translate each logical cell in reading order; preserve grid/merge properties; repeated merge continuations are not duplicate text|
|simple headers/footers|translate and patch their parts|
|simple footnotes/endnotes|translate note text; preserve reference IDs and separator notes; unsupported constructs inside a note follow this table|
|hyperlinks|translate visible text; preserve relationship/anchor; block malformed or cross-boundary reconstruction|
|bookmarks|preserve boundary markers as protected tokens; block crossing/overlap that cannot be represented without movement|
|fields|preserve instructions and cached result, ignore field result for translation, and warn; block delivery when the field exposes translatable text required by the selected profile|
|drawings/images with no text-bearing OOXML|preserve but ignore; informational coverage record only|
|text boxes, WordArt, SmartArt, drawing text or text-bearing alternate content|preserve original but block translated DOCX delivery because visible text would be untranslated|
|tracked changes (`w:ins`, `w:del`, moves)|block; user must accept/reject changes before intake|
|content controls|translate only unlocked, unbound, non-repeating controls whose descendants otherwise satisfy Level 1; block data-bound, locked, repeating or structurally complex controls|
|embedded objects, macros, equations with translatable text, custom XML text dependencies|preserve package but block unless an explicit profile proves they are non-translatable|
|comments|preserve but ignore and warn when present; they are not deliverable body translation|

Inspection reports counts and locations for every category before processing. “Preserve but ignore” is safe only for non-visible/non-required content; otherwise it becomes a blocker. DOCX Level 1 makes no claim about generic layout fidelity, pagination or arbitrary OOXML.

## Other formats

An XLSX template renderer copies a supplied workbook and fills only a validated `TemplateProfile`; formulas, styles, merged cells, validations and unrelated sheets are preserved and checked. PDF is inspection/reference only in MVP. XLIFF variants, PPTX, IDML, HTML/XML and CSV/TXT require independent contracts and goldens rather than inheritance of MQXLIFF/DOCX promises.
