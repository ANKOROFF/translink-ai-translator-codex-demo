"""The Phase 2 library-first MQXLIFF walking skeleton."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from translink.adapters.mqxliff import InspectionReport, MQXLIFFAdapter, MQXLIFFExtraction
from translink.core.errors import UnsupportedArtifactError
from translink.qa.findings import ValidationResult
from translink.translation.mock import MockMode, MockTranslator

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MQXLIFFSliceResult:
    extraction: MQXLIFFExtraction
    rendered_bytes: bytes
    validation: ValidationResult
    render_seconds: float
    validation_seconds: float

    @property
    def inspection(self) -> InspectionReport:
        return self.extraction.inspection


def run_mqxliff_slice(
    path: Path,
    mode: MockMode = "identity",
    selected_unit_ids: frozenset[str] | None = None,
) -> MQXLIFFSliceResult:
    """Run inspect → extract → deterministic mock → patch → validate entirely locally."""

    adapter = MQXLIFFAdapter()
    source_bytes = path.read_bytes()
    detection = adapter.detect(source_bytes, path.name)
    if not detection.supported:
        raise UnsupportedArtifactError("; ".join(detection.reasons))
    extraction = adapter.extract_path(path)
    translator = MockTranslator(mode)
    units = extraction.units
    if selected_unit_ids is not None:
        selected = set(selected_unit_ids)
        translated = tuple(
            translator.translate_unit(unit) if unit.unit_id in selected else unit for unit in units
        )
    else:
        translated = translator.translate(units)
    render_started = perf_counter()
    rendered = adapter.render(extraction, translated)
    render_seconds = perf_counter() - render_started
    validation_started = perf_counter()
    validation = adapter.validate_round_trip(source_bytes, rendered, extraction)
    validation_seconds = perf_counter() - validation_started
    logger.info(
        "mqxliff_slice_complete artifact_sha256=%s units=%d mode=%s findings=%d",
        extraction.artifact.sha256,
        len(extraction.units),
        mode,
        len(validation.findings),
    )
    return MQXLIFFSliceResult(extraction, rendered, validation, render_seconds, validation_seconds)
