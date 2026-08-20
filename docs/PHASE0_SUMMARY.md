# Phase 0 summary

## What was found

33 business artifacts plus `.gitkeep` were audited without modifying raw data. The corpus is dominated by OOXML DOCX (22), with one production MQXLIFF, two text PDFs, a tracker XLSX, MSG/TXT workflow evidence and JPEG controls. SHA-256 manifest and detailed inspection JSON provide regression baselines.

## Confirmed workflows and critical formats

Pikh­ta Bank confirms a multi-stage RU→EN production process rather than page translation: order → source → preparation → translation/MT review → MemoQ QA → layout. MQXLIFF is the strongest canonical translation representation observed because its target is explicit and its source/IDs/tags can be deterministically protected. DOCX is important but is structurally rich; PDF is a layout/reference artifact, not a universal editable format.

## Unexpected / risks

The Pikh­ta tracker exposes human-stage allocation and a distinction between a 42-page PDF and a 37-page DOCX. Prepared DOCX variants materially differ from original source, confirming that “same filename” is not enough. MQXLIFF carries 6,820 segments and tens of thousands of tags; careless XML/LLM handling will corrupt round-trip. No customer glossary template or final delivery package is present.

## MVP recommendation and readiness

Propose a narrowly scoped MQXLIFF RU→EN workflow, deterministic integrity/QA, controlled glossary mapping and review queue. Do not commit to arbitrary PDF reconstruction, broad DOCX fidelity, TM or providers. The project is ready for an architecture session only after deciding first contractual deliverable, CAT compatibility, v1 formats and security/data-processing policy.
