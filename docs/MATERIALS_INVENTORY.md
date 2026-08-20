# Materials inventory

The original private audit pack was removed from the public demo repository before publication.

Public repository rules:

- do not commit customer source files;
- do not commit customer manifests, hashes, mail exports, or workflow reconstructions;
- keep only synthetic or explicitly sanitized demo materials in `demo/` and `templates/`;
- use local ignored folders such as `input/`, `work/`, `jobs/`, and `output/` for live customer work.

For demo purposes, the safe materials that remain in git are:

- `demo/direct_chatgpt/` for the browser-only scenario;
- `demo/codex_agent/` for the Codex Agent scenario;
- `templates/customer_glossary_input_template.xlsx` for customer glossary intake.

If you need to audit private materials locally, generate those reports outside the public publication flow and do not push them to git.
