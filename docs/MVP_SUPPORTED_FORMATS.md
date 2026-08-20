# MVP supported formats

| Input | Output | MVP boundary |
|---|---|---|
| MQXLIFF | MQXLIFF | Existing lossless target-only adapter |
| DOCX | DOCX | Level 1 paragraphs, tables, headers/footers and basic runs; complex visible structures are warned |
| XLSX | XLSX | Text cells only; formulas, numeric cells, styles, sheets and merged cells are retained |
| TXT / CSV | same format | Textual lines/cells; CSV dialect is detected conservatively |
| PDF with text layer | DOCX | Page/block text extraction; original PDF layout is not reproduced |
| Scanned PDF / image | DOCX when optional OCR is packaged | OCR is an optional capability and reports unavailable rather than fabricating text |

DOCX template mode is intentionally conservative. It is appropriate for
explicit text placeholders and deterministic paragraph/table mappings; an
ambiguous mapping requires review rather than invented sections.
