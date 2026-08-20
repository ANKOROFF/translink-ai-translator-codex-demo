# Open questions

|Group|Question|Why / decision affected|Priority|
|---|---|---|---|
|Business|Which first workflow must be commercially accepted: MQXLIFF return, DOCX target, or translated PDF? |canonical input/output and acceptance tests|BLOCKER|
|CAT workflow|Can the application deliver/import MemoQ MQXLIFF directly, and which MemoQ versions/projects are supported? |adapter compatibility, round-trip test strategy|BLOCKER|
|Input/output|Which formats are contractually required in v1 and which exact sample files are authoritative? |MVP boundary and renderer scope|BLOCKER|
|Glossary|What is the actual client XLSX template(s), required columns and approval lifecycle? |glossary import/export and data model|HIGH|
|Languages|What language pairs and language-specific reviewers are in first rollout? |segmentation, prompts/rules, QA|HIGH|
|QA|Which errors block delivery; which checks and thresholds are accepted? |QA policy and human-review queue|HIGH|
|Human review|Who approves terminology and segment corrections; where are approved decisions retained? |knowledge governance / later TM|HIGH|
|DTP|For PDF deliverables, is editable layout source supplied and who owns final DTP? |whether PDF creation is in scope|HIGH|
|Security|May external APIs receive client documents; required retention/encryption/audit rules? |provider use, persistence, deployment|BLOCKER|
|Knowledge operations|Who owns/hosts/backs up the narrow knowledge API, which identity/approval roles apply, and what cache-staleness policy is acceptable? |four-user launch gate; the local-document/central-knowledge boundary is already decided|BLOCKER|
|Windows release|Who owns the code-signing certificate/release channel and may users launch a one-click signed installer upgrade? |pilot packaging and support|HIGH|
|Retention|Which default content-retention, legal-hold and secure-delete policy does each client require? |artifact cleanup/privacy contract|HIGH|
|Licensing|Which CAT, Office/LibreOffice, OCR and provider licenses are available? |legal technical choices|MEDIUM|
|Performance|What SLA, document size distribution, concurrency and recovery expectations beyond “up to 1000 pages”? |job orchestration/resume design|MEDIUM|
