# ADR-011: Unit-centric canonical model
Status: accepted; supersedes ADR-002.

Use typed artifact relations plus an `ExtractionManifest` and ordered, chunk-persisted `TranslationUnit`s. Portable core semantics stop at unit text/tokens, coarse structural kind, bounded context and provenance. All exact XML/OOXML/template structure and reconstruction addresses remain adapter-owned. This keeps cross-format workflows possible without pretending to model Word, InDesign or PDF layout.
