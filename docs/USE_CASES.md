# Use cases

Evidence labels refer to files in `MATERIALS_INVENTORY.md`; requirements supplied by the client are marked “stated requirement”.

## Translation

|UC-ID|Name / actor|Input / optional|Output / transformation / validation|Human action & constraints|Evidence / confidence|
|---|---|---|---|---|---|
|TR-01|RU→EN structured financial translation / translator|Russian DOCX, related PDF; optional glossary|English DOCX/CAT target; translate paragraphs, tables, headers/footers; preserve numbers/layout semantics|Preparation, translation, MT review, QA, layout; do not treat PDF as renderer input|sanitized finance demo evidence; CONFIRMED|
|TR-02|CAT-target completion / translator|MQXLIFF + optional termbase|updated MQXLIFF / CAT export; modify target only|IDs, source and tags immutable; QA tag parity|required by MQXLIFF; CONFIRMED|
|TR-03|Technical EN source translation / translator|one or batch DOCX; optional glossary|required target format unknown|dense tables/certificates need structure-preserving extraction|sanitized technical certification demo; HIGH_CONFIDENCE|
|TR-04|Multilingual formal translation / translator|ZH patent or FR/RU official DOCX|target unspecified|language/profile and terminology must be selected|sanitized multilingual formal-document evidence; HIGH_CONFIDENCE|

## Glossary extraction

|UC-ID|Actor|Input / optional|Output / validation|Constraint|Evidence / confidence|
|---|---|---|---|---|---|
|GL-01|terminologist|document/archive; optional client XLSX template|glossary XLSX following template|candidate terms cannot auto-become approved|stated requirement; HIGH_CONFIDENCE|
|GL-02|translator|client bilingual or monolingual glossary|translation constraints and exceptions report|schema is client-specific; rare languages possible|stated requirement; HIGH_CONFIDENCE|

## Glossary transformation

|UC-ID|Actor|Input|Output / validation|Evidence / confidence|
|---|---|---|---|---|
|GT-01|project manager / translator|client glossary XLSX + template|normalized/exported XLSX in template columns, no manual post-processing where possible|stated requirement; HIGH_CONFIDENCE|

## QA

|UC-ID|Actor|Input|Output / validation|Evidence / confidence|
|---|---|---|---|---|
|QA-01|reviewer|MQXLIFF|QA warnings, tag/source/target integrity, targeted review|MemoQ warnings and OKK stage; CONFIRMED|
|QA-02|translator|translated structured document|only contentious segments / report|numeric, identifier, terminology and formatting checks deterministic where possible|stated requirement + sanitized finance demo; HIGH_CONFIDENCE|

## Format conversion / DTP-adjacent

|UC-ID|Actor|Input|Output|Constraints|Evidence / confidence|
|---|---|---|---|---|---|
|FD-01|DTP specialist|translated DOCX plus source layout reference PDF|client-ready translated PDF|layout is a separate service; no guarantee for arbitrary PDFs|sanitized finance demo; HIGH_CONFIDENCE|
|FD-02|preparation specialist|source DOCX/PDF|CAT-ready/prepared DOCX or CAT package|preparation can change structure substantially|sanitized finance demo; HIGH_CONFIDENCE|
