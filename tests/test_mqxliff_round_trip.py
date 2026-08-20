from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import pytest

from translink.adapters.mqxliff import MQXLIFFAdapter
from translink.core.errors import RenderError
from translink.translation import MockTranslator
from translink.workflows.mqxliff_slice import run_mqxliff_slice


def _codes(result) -> set[str]:
    return {finding.code for finding in result.findings}


def test_identity_round_trip_is_byte_identical(basic_path) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(basic_path)
    rendered = adapter.render(extraction, MockTranslator("identity").translate(extraction.units))
    assert rendered == extraction.source_bytes
    assert adapter.validate_round_trip(extraction.source_bytes, rendered).passed


def test_marker_changes_only_selected_target_content(basic_path) -> None:
    result = run_mqxliff_slice(basic_path, "marker", frozenset({"mqxliff:u1"}))
    assert result.validation.passed
    assert b"[MOCK:u1]" in result.rendered_bytes
    assert b"[MOCK:u2]" not in result.rendered_bytes
    assert result.rendered_bytes != result.extraction.source_bytes


def test_validator_detects_source_id_guid_and_malformed_target(basic_path) -> None:
    adapter = MQXLIFFAdapter()
    original = basic_path.read_bytes()
    changed_source = original.replace(b"Open <bpt", b"Changed <bpt", 1)
    changed_id = original.replace(b'id="u1"', b'id="changed"', 1)
    changed_guid = original.replace(b"guid-1", b"guid-changed", 1)
    malformed_target = original.replace(b"</target>", b"</target-broken>", 1)
    assert "INT-001" in _codes(adapter.validate_round_trip(original, changed_source))
    assert "INT-002" in _codes(adapter.validate_round_trip(original, changed_id))
    assert "INT-005" in _codes(adapter.validate_round_trip(original, changed_guid))
    assert "INT-004" in _codes(adapter.validate_round_trip(original, malformed_target))


def test_real_golden_identity_and_selected_marker_preserve_raw(golden_path) -> None:
    before_hash = sha256(golden_path.read_bytes()).hexdigest()
    identity = run_mqxliff_slice(golden_path, "identity")
    assert identity.inspection.unit_count == 6820
    assert identity.inspection.language_pair is not None
    assert (identity.inspection.language_pair.source, identity.inspection.language_pair.target) == (
        "ru",
        "en",
    )
    assert identity.inspection.memo_q_guid_count == 6820
    assert identity.rendered_bytes == identity.extraction.source_bytes
    assert identity.validation.passed

    selected = frozenset(unit.unit_id for unit in identity.extraction.units[:3])
    marker = run_mqxliff_slice(golden_path, "marker", selected)
    assert marker.validation.passed
    assert marker.rendered_bytes != marker.extraction.source_bytes
    for unit in identity.extraction.units[:3]:
        assert f"[MOCK:{unit.external_id}]".encode() in marker.rendered_bytes
    assert sha256(golden_path.read_bytes()).hexdigest() == before_hash


def test_renderer_rejects_changed_canonical_identity(basic_path) -> None:
    adapter = MQXLIFFAdapter()
    extraction = adapter.extract_path(basic_path)
    changed = replace(extraction.units[0], external_id="other")
    with pytest.raises(RenderError, match="identity"):
        adapter.render(extraction, (changed, *extraction.units[1:]))
