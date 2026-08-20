# Translink AI Translator — agent contract

This repository is a format-preserving document translation and terminology
workspace. Work only here. `samples/raw/` is immutable: never edit, rename,
move, delete, or regenerate it; use approved derived fixtures only. Never
touch other VPS projects, Docker, system services, or use sudo. Do not
commit/push unless explicitly asked.

Architecture rules:

- artifacts have explicit roles;
- core owns format-neutral translation units, provenance, glossary, QA, and
  persisted state;
- adapters own exact format metadata and reconstruction;
- never use an LLM to rebuild files, XML, OOXML, tags, IDs, UUIDs, or layout
  from scratch;
- never translate by physical page;
- use structural/CAT units, bounded batches, and deterministic validation;
- glossary, approved terminology, TM, and execution cache are distinct;
- model or web suggestions are never approved knowledge without explicit human
  approval.

Keep provider-specific logic in `providers/`; keep format logic in adapters and
add contract/golden coverage before enabling an adapter. An adapter must
detect, inspect, validate, extract, render or patch, round-trip validate, and
report unsupported visible content instead of silently dropping it.

Checkpoint external/model work; preserve correlation IDs and redacted audit
records. Use SQLite repositories for MVP; do not add Redis, brokers,
microservices, or Docker without an approved ADR. API keys only via secure OS
storage in production; never through source, UI, or logs.

Before implementation, read `docs/ARCHITECTURE.md`, `docs/DATA_MODEL.md`,
`docs/ADAPTER_SPEC.md`, `docs/PIPELINE.md`, `docs/QA_SPEC.md`, and relevant
ADRs. Add focused unit/contract tests plus golden regression for format work.

## Operating modes

### 1. `CHAT`

Discussion only. No translation job is executed.

### 2. `DIRECT_CHATGPT`

Use for one small document or a few lightweight files that safely fit in a
single strong file-aware LLM context.

Operator-facing pack must stay minimal and portable:

- `TRANSLINK_RULES.md`;
- one source document;
- optional template;
- optional glossary;
- optional short reference material only when it materially changes the result.

Expected outputs:

- translated document;
- `job_glossary.xlsx`;
- `review_notes.md` only when real unresolved issues remain.

If no template is provided, the source document is the formatting master.
Prefer copying the original and replacing only translatable text rather than
rebuilding the document. Operator instructions for this mode must not require
Python/CLI. If the browser LLM cannot reliably return a format-preserving
document plus a sufficiently rich `job_glossary.xlsx`, it must stop and route
the job to `CODEX_AGENT` instead of improvising a partial result.

### 3. `CODEX_AGENT`

Use for large documents, several documents, MQXLIFF, archives, OCR, complex
tables/layout, or any job that does not safely fit a single Direct LLM pass.

The operator flow is always two-step:

- first prompt: repository bootstrap, update check, `.venv` setup, and
  health-check;
- second prompt: document intake plus sequential translation execution.

Use the product prompts under `prompts/` and keep them aligned with the
repository behavior.

Repository workspace convention for demo and manual agent work:

- original task files go to `input/<job_id>/`;
- temporary and persisted runtime state go to `work/<job_id>/`;
- final client-facing results go to `output/<job_id>/`.

Process sequentially file by file or batch by batch. Resume from persisted
state when interrupted instead of restarting. Reuse the existing engine,
batching, glossary, QA, and persistence/resume capabilities; do not replace
working translation cores unless a concrete failure requires it.

On every start, check git updates first. Auto-update is allowed only as
fast-forward on a clean worktree. If local changes exist and incoming updates
also exist, stop and explain the issue instead of merging automatically.

The customer glossary input must stay simple. Use
`templates/customer_glossary_input_template.xlsx` for operator-facing input.
Keep the richer multi-sheet `job_glossary.xlsx` as the internal/output
workspace artifact.

Default `job_glossary.xlsx` for `CODEX_AGENT` is a rich review pack, not a
minimal export. Target the following core sheets unless a client template
requires a compatible naming variant:

- `Glossary`
- `Occurrences`
- `Abbreviations`
- `File_Manifest`
- `Coverage`
- `Candidate_Audit`
- `Validation_Sources`
- `Needs_Review`
- `QA_Report`

For multi-language jobs, keep the shared audit sheets above and add
language-specific glossary views when they materially improve readability.

Glossary extraction policy is recall-first:

- do not rely only on repeated 3+ phrases;
- include abbreviations, defined terms, title/header/table-label terms,
  customer glossary terms, reference-translation evidence, and domain terms
  from supporting materials;
- include abbreviations from one reliable occurrence; unresolved expansions go
  to `Needs_Review`;
- include defined terms from one reliable definition pattern occurrence;
- include title/header/table-label terms from one domain-relevant occurrence;
- include general multi-word terms from two reliable occurrences;
- allow lower-salience phrases only with stronger evidence or at least three
  occurrences.

Terminology validation is layered:

- first local corpus, template, glossary, and reference-translation evidence;
- then official primary sources only for high-salience, disputed, unconfirmed,
  or abbreviation-expansion gaps;
- every official lookup must be recorded with authority, URL, access date, and
  evidence note in the glossary pack or adjacent review artifact.

Terminology research may use only verified official primary sources, and every
new web-derived term remains `CANDIDATE` until explicit human approval. See
`TRANSLINK_RULES.md`, `docs/WORKFLOW_RU.md`, and the product prompts.
