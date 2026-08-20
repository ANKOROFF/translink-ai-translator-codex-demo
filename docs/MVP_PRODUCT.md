# MVP product

Translink Translator is a local Windows web application: the launcher starts a
loopback backend and opens the browser. Customer files, SQLite state, job
history and outputs remain in the local workspace. The UI never exposes XML,
SQLite, Python, Git or provider HTTP details.

The MVP flow is: attach a supported source (and optional glossary/template),
describe the request in Russian, confirm the interpreted task, start the job,
watch polling progress, review exceptions, and download the output plus the
always-created `job_glossary.xlsx`.

When deterministic QA requires review, the exception panel shows source,
candidate target, Russian reason and rule code. A user can explicitly accept a
terminology-only exception, edit a target (which reruns deterministic QA), or
retry only that unit through the configured provider route. Decisions are
durable; after the final open item is resolved the job renders and publishes
without retranslating accepted units.

MQXLIFF uses this same queue. Its edit form carries controlled inline markers
while the original adapter-owned payload remains private; missing, invented or
reordered markers are rejected before the lossless patcher renders and validates
the final MQXLIFF.

The application defaults to the configurable `openai/gpt-5.6-luna` route.
The API key is supplied at first run or through the environment in development;
it is never written to the repository or technical logs.
