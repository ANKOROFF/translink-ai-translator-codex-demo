# Phase 2 — MQXLIFF deterministic vertical slice

## Implemented scope

Phase 2 implements the frozen library-first walking skeleton only:

```text
MQXLIFF bytes → detect → inspect → unit-centric extraction → MockTranslator
→ target-inner-content byte patch → reparse/invariant QA
```

There is no database, UI, network/provider call, terminology workflow, DOCX handling or persisted customer-derived output. The implementation uses `lxml` already present in the Phase 0 audit environment; the only production dependency recorded in `pyproject.toml` is `lxml`.

`src/translink/core/` holds portable artifact/language/unit/token/revision values. `src/translink/adapters/mqxliff/` owns XLIFF/MemoQ namespaces, target byte spans, raw inline payloads and GUIDs. `MockTranslator` is provider-independent and has deterministic `identity` and `marker` modes. The workflow is callable as a pure library function; tests write only pytest temporary files where needed.

## Real golden evidence

Read-only artifact:

`samples/raw/private-golden.mqxliff`

|Observation|Actual result|
|---|---:|
|SHA-256|`4463203763cc9eeaf11fce70ba466ff5b2f3c8d3b57ea77cb1ac6568b5eaf93f`|
|Size|11,642,023 bytes|
|XML|XLIFF 1.2, default XLIFF namespace, `MQXliff` MemoQ namespace|
|Languages|`ru` → `en`|
|`trans-unit` count / unique IDs|6,820 / 6,820|
|MemoQ `segmentguid` present / unique|6,820 / 6,820|
|Target elements missing|0|
|Source inline direct-child counts|`bpt` 3,790; `ept` 3,790; `ph` 576; `x` 12|
|Target inline direct-child counts|`bpt` 3,803; `ept` 3,803; `ph` 576; `x` 12|

The identity route returns byte-identical output. The marker route changes selected target text to `[MOCK:<id>] …`; it passes reparse/invariant QA with zero findings. The golden test computes the raw SHA-256 before and after both runs and verifies it is unchanged.

## Preservation and QA strategy

`lxml` securely parses XML for detection, mixed-content semantics and final validation. A small lexical scanner separately records only direct existing `trans-unit/target` inner byte ranges. Rendering works on a copy of original bytes and replaces those ranges from end to start. It never serializes the XML tree, updates statuses, inserts missing targets or recreates non-target XML.

Target inline elements are copied from adapter-owned raw payloads. Text is escaped into the source encoding. Each inline occurrence has an adapter-generated unique ID; renderer and validator require exactly the original target occurrence sequence and matching pair IDs. All bytes outside target inner content are compared exactly, in addition to unit count, source fingerprints, IDs, GUIDs, language/namespaces, target presence and controlled placeholder invariants.

Observed MemoQ peculiarity: paired `bpt/ept` uses `rid` (not the distinct element `id`) as the pairing identity and can use legal crossing pairs. The adapter therefore validates matched `rid` values plus the exact original occurrence order; it does not incorrectly require XML-style stack nesting. `ADAPTER_SPEC.md` was minimally corrected to document this actual XLIFF behavior.

Stable slice QA codes include `INT-001` source mutation, `INT-002` external ID mutation, `INT-003` unit-count mutation, `INT-004` malformed XML, `INT-005` GUID mutation, `INT-006` structural/non-target-byte mutation, `TAG-001` parity, `TAG-002` pair/order topology and `CNT-001` target missing/empty.

## Tests and tooling

From the repository root:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

The synthetic public suite covers detection, mixed content, paired and crossing tags, missing target, invalid pair, missing/duplicate/reordered placeholder attempts, source/ID/GUID mutations and malformed target XML. It runs without customer data. The private golden test skips with a clear reason when the local raw file is unavailable.

Latest local result: `13 passed in 13.39s`; Ruff check and format check pass.

## Performance evidence

On this Linux/Python 3.12.3/lxml 6.1.1 worker, the real file ran as follows:

|Route|Total|Extract|Render|Round-trip validation|
|---|---:|---:|---:|---:|
|identity|6.134 s|2.010 s|0.062 s|3.555 s|
|marker, 3 units|6.962 s|2.130 s|0.053 s|4.386 s|

The one-process measurement reported maximum RSS of 273,440 KiB (about 267 MiB). This is an observed baseline for the current normal-DOM, unit-resident first slice, not a large-document memory guarantee. Future persistence/chunking work must retain its memory budget gate.

## Known limitations

- Only XLIFF 1.2 with MemoQ `x-memoq` datatype is accepted.
- Target lifecycle support is extended by [Phase 2.1](PHASE2_1_MQXLIFF_TARGET_LIFECYCLE.md): empty and self-closing targets can receive content, and a missing target can be inserted under the documented synthetic-only MemoQ compatibility limit. CAT status updates remain out of scope.
- Non-element markup directly inside target content (comments, CDATA, processing instructions) is rejected rather than silently rewritten.
- This slice retains all units in memory and has no SQLite checkpoint/resume behavior.
- No real provider, terminology/TM, linguistic QA, DOCX, UI or packaged application exists yet.

## Next step

Implement **M4 only**: minimal SQLite job/unit/attempt checkpoints and immutable artifact-store registration around this proven MQXLIFF slice, with restart/file-system boundary fault tests.
