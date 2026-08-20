# Format matrix

|Format|Samples|Use cases|Read complexity|Write complexity|Structure preservation|Round-trip|OCR|required for MVP?|Recommended later approach|Risks|
|---|---:|---|---|---|---|---|---|---|---|---|
|DOCX|22|structured translation, preparation, layout|medium|high|only explicit Level 1: ordinary paragraphs/lists/tables, simple headers/footers/notes/hyperlinks; blockers per ADAPTER_SPEC|medium; source-specific|No|Yes, constrained Level 1 only|surgical OOXML text patch in copied package; `python-docx` inspection/prototype only|fields, tracked changes, controls, drawing/text boxes, alternate content, formatting redistribution|
|MQXLIFF|1|CAT translation/QA|medium|medium|very high with original-byte target span patch|high|No|Yes, first CAT adapter|namespace-aware semantic parse + lexical target span patch + reparse/invariant QA; no whole-tree production serialization|vendor extensions, mixed content, inline topology, missing targets/status changes outside first contract|
|PDF|2|layout reference/input|medium text / high scan|very high|low without source layout|low|No for samples; conditional later|text detection first; route to source DOCX/CAT or DTP/OCR adapter|PDF text order, fonts, reflow, arbitrary layout|
|XLSX|1|production tracker; future glossary template|medium|medium|high template fidelity requirement|high for values, medium for styles|No|Template-driven glossary export, not core translation|OpenXML/XLSX adapter; preserve workbook template|merged cells, styles, validations, formulas|
|MSG|2|order/workflow evidence|medium|N/A|N/A|N/A|No|No|read-only metadata/attachment extractor|privacy, proprietary Outlook structure|
|TXT|3|order instructions|low|low|low|high|No|No|UTF-8 parser|personal data, semi-structured text|
|JPG|2 (1 duplicate)|assignment/QA visual|low metadata|N/A|N/A|N/A|No|No|metadata only unless review says OCR|image text / visual context unavailable|

“Suitable for MVP” is a scope recommendation, not a production-library installation decision.
