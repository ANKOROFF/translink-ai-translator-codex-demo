from __future__ import annotations

from dataclasses import replace

import pytest
from lxml import etree

from translink.adapters.mqxliff import MQXLIFFAdapter, TargetMutation
from translink.core.errors import ExtractionError, InvalidPlaceholderStructureError
from translink.core.models import TargetLifecycle, TargetRevision, TextToken
from translink.translation import MockTranslator


def test_detect_requires_xliff_and_memoq_signals(basic_path) -> None:
    adapter = MQXLIFFAdapter()
    detection = adapter.detect(basic_path.read_bytes(), basic_path.name)
    assert detection.supported
    assert detection.confidence == "high"
    assert not adapter.detect(b"<root><file /></root>", "fake.mqxliff").supported


def test_inspect_and_extract_mixed_content(basic_path) -> None:
    extraction = MQXLIFFAdapter().extract_path(basic_path)
    report = extraction.inspection
    assert report.xliff_version == "1.2"
    assert report.language_pair is not None
    assert (report.language_pair.source, report.language_pair.target) == ("ru", "en")
    assert report.unit_count == report.source_count == report.target_count == 2
    assert report.missing_target_count == 0
    assert report.memo_q_guid_count == 2
    assert report.source_inline_counts == {"bpt": 1, "ept": 1, "ph": 1}
    assert report.target_inline_counts == {"bpt": 1, "ept": 1, "ph": 1}
    first = extraction.units[0]
    assert first.external_id == "u1"
    assert [token.kind for token in first.target.tokens if hasattr(token, "kind")] == [
        "bpt",
        "ept",
        "ph",
    ]


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "reordered"])
def test_renderer_blocks_placeholder_mutations(basic_path, mutation: str) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(basic_path)
    first = extraction.units[0]
    tokens = list(first.target.tokens)
    placeholders = [index for index, token in enumerate(tokens) if hasattr(token, "occurrence_id")]
    if mutation == "missing":
        del tokens[placeholders[0]]
    elif mutation == "duplicate":
        tokens.insert(placeholders[-1], tokens[placeholders[-1]])
    else:
        tokens[placeholders[0]], tokens[placeholders[1]] = (
            tokens[placeholders[1]],
            tokens[placeholders[0]],
        )
    replacement = replace(first, target=TargetRevision(tuple(tokens), "mock"))
    with pytest.raises(InvalidPlaceholderStructureError):
        adapter.render(extraction, (replacement, *extraction.units[1:]))


def test_crossing_pairs_are_valid_xliff_topology(fixture_dir) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(fixture_dir / "crossing_pairs.mqxliff")
    rendered = adapter.render(extraction, MockTranslator("identity").translate(extraction.units))
    assert adapter.validate_round_trip(extraction.source_bytes, rendered).passed


def test_missing_target_is_reported(fixture_dir) -> None:
    adapter = MQXLIFFAdapter()
    source = (fixture_dir / "missing_target.mqxliff").read_bytes()
    result = adapter.validate_round_trip(source, source)
    assert any(finding.code == "CNT-001" for finding in result.findings)


def test_invalid_pair_is_reported(fixture_dir) -> None:
    adapter = MQXLIFFAdapter()
    source = (fixture_dir / "invalid_pair.mqxliff").read_bytes()
    result = adapter.validate_round_trip(source, source)
    assert any(finding.code == "TAG-002" for finding in result.findings)


@pytest.mark.parametrize("fixture_name", ["empty_target.mqxliff", "self_closing_target.mqxliff"])
def test_empty_and_self_closing_targets_accept_target_mutation(
    fixture_dir, fixture_name: str
) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(fixture_dir / fixture_name)
    unit = extraction.units[0]
    assert unit.target.lifecycle is TargetLifecycle.EMPTY
    tokens = (
        (TextToken("Translated "), *unit.source_tokens[1:])
        if fixture_name == "self_closing_target.mqxliff"
        else (TextToken("Translated text."),)
    )
    mutation = TargetMutation(TargetRevision(tokens, "mock", TargetLifecycle.MACHINE_CANDIDATE))
    rendered = adapter.render_mutations(extraction, {unit.unit_id: mutation})
    assert b'mq:status="Draft"' in rendered
    assert b'<target mq:status="Draft"/>' not in rendered
    assert adapter.validate_round_trip(extraction.source_bytes, rendered, extraction).passed


def test_missing_target_is_inserted_after_source_in_xliff_namespace(fixture_dir) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(fixture_dir / "missing_target.mqxliff")
    unit = extraction.units[0]
    assert unit.target.lifecycle is TargetLifecycle.ABSENT
    rendered = adapter.render_mutations(
        extraction,
        {
            unit.unit_id: TargetMutation(
                TargetRevision(
                    (TextToken("Translated text."),), "mock", TargetLifecycle.MACHINE_CANDIDATE
                )
            )
        },
    )
    assert b"</source><target>Translated text.</target>" in rendered
    root = etree.fromstring(rendered)
    target = root.find(".//{urn:oasis:names:tc:xliff:document:1.2}target")
    assert target is not None
    assert etree.QName(target).namespace == "urn:oasis:names:tc:xliff:document:1.2"
    assert target.text == "Translated text."
    assert adapter.validate_round_trip(extraction.source_bytes, rendered, extraction).passed


def test_validator_rejects_wrong_namespace_and_duplicate_target(fixture_dir) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(fixture_dir / "missing_target.mqxliff")
    unit = extraction.units[0]
    rendered = adapter.render_mutations(
        extraction,
        {
            unit.unit_id: TargetMutation(
                TargetRevision(
                    (TextToken("Translated."),), "mock", TargetLifecycle.MACHINE_CANDIDATE
                )
            )
        },
    )
    wrong_namespace = rendered.replace(b"<target>Translated.", b'<target xmlns="">Translated.')
    duplicate_target = rendered.replace(
        b"</target></trans-unit>", b"</target><target>Duplicate.</target></trans-unit>"
    )
    assert "INT-006" in {
        finding.code
        for finding in adapter.validate_round_trip(
            extraction.source_bytes, wrong_namespace, extraction
        ).findings
    }
    assert "INT-006" in {
        finding.code
        for finding in adapter.validate_round_trip(
            extraction.source_bytes, duplicate_target, extraction
        ).findings
    }


def test_extraction_rejects_input_target_in_wrong_namespace(fixture_dir) -> None:
    adapter = MQXLIFFAdapter()
    invalid = (
        (fixture_dir / "missing_target.mqxliff")
        .read_bytes()
        .replace(b"</source>", b'</source><target xmlns="">Not XLIFF.</target>')
    )
    with pytest.raises(ExtractionError, match="not in the XLIFF namespace"):
        adapter.extract_bytes(invalid)
