# Phase 2.1 — MQXLIFF target lifecycle hardening

## Scope and contract

This increment extends the proven Phase 2 lossless MQXLIFF path without adding a provider, persistence, UI or CAT workflow semantics. The adapter now represents a target independently of external MemoQ status:

|Input form|Portable lifecycle at extraction|Explicit target mutation|
|---|---|---|
|populated `<target>…</target>`|`populated`|patch inner mixed content only|
|empty `<target></target>`|`empty`|patch inner content; preserve attributes|
|self-closing `<target/>`|`empty`|expand that exact element in place; preserve attributes|
|no target direct child|`absent`|insert minimal `<target>…</target>` immediately after `source`|

The portable lifecycle also reserves `machine_candidate`, `human_edited` and `approved`. These are application facts, not XLIFF/MemoQ status claims. `TargetMutation` has an explicit `external_status_policy`; its only supported value is `PRESERVE`. It never marks a segment translated, confirmed, reviewed or approved, and it does not create vendor attributes.

## Preservation strategy

The XML tree is used only for semantic extraction and validation. A lexical scanner finds direct `source`/`target` byte locations. Rendering copies original bytes and allows exactly one of the following per changed unit:

- target inner-content replacement;
- self-closing target expansion in the same byte location;
- one namespaced target insertion immediately after the direct source element.

All other bytes must compare exactly. The validator separately requires one direct XLIFF-namespace target in rendered units, unchanged source fingerprint, external ID, MemoQ GUID, target attributes for pre-existing targets, unit count, language pair and root namespace map. It detects duplicate or wrong-namespace targets as `INT-006`.

For previously empty/absent targets, reconstructed inline tokens are checked against source placeholder kind/pair sequence, while occurrence IDs remain adapter-local to each source/target side. `bpt`/`ept` pairing remains `rid`-based and may legally cross. Non-element markup directly in target mixed content remains conservatively rejected rather than rewritten.

## Evidence

Public fixtures cover explicit empty, self-closing, missing target, preserved target attributes, XLIFF namespace insertion, source-derived `bpt`/`ept`/`ph` reconstruction, legal crossing pairs, wrong namespace, duplicate target, placeholder corruption, source/ID/GUID mutation and malformed XML.

The existing private real MemoQ golden remains the regression baseline: 6,820 units, `ru` → `en`, 6,820 persistent IDs and GUIDs, with source inline counts `bpt` 3,790, `ept` 3,790, `ph` 576 and `x` 12. Its identity and selected target-marker routes are required to pass unchanged; raw SHA-256 remains `4463203763cc9eeaf11fce70ba466ff5b2f3c8d3b57ea77cb1ac6568b5eaf93f`.

On the local Linux/Python 3.12/lxml worker after this change, the real artifact completed identity in about **4.99 s** and a three-unit marker route in about **5.08 s**; extraction was about 2.30/2.35 s and validation about 2.29/2.44 s respectively. This is within the Phase 2 baseline variation and shows no material target-lifecycle regression on the populated-target path.

## Compatibility limit

Synthetic missing-target insertion proves XLIFF namespace and preservation behavior, not every MemoQ import path. Full CAT interoperability for inserting a target into a previously untranslated segment must be validated later against a real untranslated MQXLIFF export from the customer's MemoQ workflow.

## Commands

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
git diff --check
```

## Next step

M4 only: minimal SQLite job/unit/attempt checkpoints and immutable artifact-store registration around the proven MQXLIFF path, with restart and file/DB-boundary fault tests.
