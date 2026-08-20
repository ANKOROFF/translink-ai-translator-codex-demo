"""Deterministic MQXLIFF 1.2 extraction, target-only patching and validation."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from xml.sax.saxutils import escape

from lxml import etree

from translink.adapters.mqxliff.lexical import (
    ElementLocation,
    UnitStructure,
    locate_unit_structures,
    scan_markup,
)
from translink.core.errors import (
    ExtractionError,
    IncompatibleArtifactError,
    InvalidPlaceholderStructureError,
    MalformedArtifactError,
    RenderError,
)
from translink.core.models import (
    ArtifactRef,
    InlineToken,
    LanguagePair,
    SourceLocation,
    TargetLifecycle,
    TargetRevision,
    TextToken,
    Token,
    TranslationUnit,
    token_fingerprint,
)
from translink.qa.findings import Finding, Severity, ValidationResult

XLIFF_NAMESPACE = "urn:oasis:names:tc:xliff:document:1.2"
MEMOQ_NAMESPACE = "MQXliff"
_NS = {"x": XLIFF_NAMESPACE, "mq": MEMOQ_NAMESPACE}


@dataclass(frozen=True, slots=True)
class Detection:
    format_name: str
    supported: bool
    confidence: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class InspectionReport:
    xliff_version: str | None
    language_pair: LanguagePair | None
    unit_count: int
    source_count: int
    target_count: int
    missing_target_count: int
    external_ids: tuple[str, ...]
    memo_q_guid_count: int
    source_inline_counts: dict[str, int]
    target_inline_counts: dict[str, int]
    namespaces: dict[str, str]
    structural_warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TargetTemplate:
    structure: UnitStructure
    target_location: ElementLocation | None
    inline_payloads: dict[str, bytes]
    source_inline_payloads: dict[str, bytes]
    original_inner: bytes | None
    target_attributes: tuple[tuple[str, str], ...]


class ExternalStatusPolicy(StrEnum):
    PRESERVE = "preserve"


@dataclass(frozen=True, slots=True)
class TargetMutation:
    target: TargetRevision
    external_status_policy: ExternalStatusPolicy = ExternalStatusPolicy.PRESERVE


@dataclass(frozen=True, slots=True)
class MQXLIFFAdapterState:
    target_templates: tuple[TargetTemplate, ...]
    segment_guids: tuple[str | None, ...]
    encoding: str


@dataclass(frozen=True, slots=True)
class MQXLIFFExtraction:
    artifact: ArtifactRef
    inspection: InspectionReport
    units: tuple[TranslationUnit, ...]
    state: MQXLIFFAdapterState
    source_bytes: bytes
    parse_seconds: float
    extraction_seconds: float


@dataclass(frozen=True, slots=True)
class _ValidationUnit:
    external_id: str
    segment_guid: str | None
    source_fingerprint: str
    target_tokens: tuple[Token, ...]
    target_count: int
    target_namespace: str | None
    target_attributes: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class _ValidationSnapshot:
    inspection: InspectionReport
    units: tuple[_ValidationUnit, ...]


class MQXLIFFAdapter:
    """Lossless MQXLIFF 1.2 extraction and narrowly-scoped target mutation."""

    def detect(self, data: bytes, filename: str = "") -> Detection:
        try:
            root = _parse_xml(data)
        except MalformedArtifactError:
            return Detection("mqxliff", False, "none", ("not well-formed XML",))
        if etree.QName(root).localname != "xliff" or root.nsmap.get(None) != XLIFF_NAMESPACE:
            return Detection("mqxliff", False, "none", ("not XLIFF 1.2 namespace",))
        file_element = root.find("x:file", _NS)
        if root.get("version") != "1.2" or file_element is None:
            return Detection("mqxliff", False, "low", ("missing XLIFF 1.2 file structure",))
        reasons = ["XLIFF 1.2 root", "XLIFF file element"]
        if MEMOQ_NAMESPACE in root.nsmap.values():
            reasons.append("MemoQ namespace")
        if file_element.get("datatype") == "x-memoq":
            reasons.append("MemoQ datatype")
        if filename.lower().endswith(".mqxliff"):
            reasons.append("mqxliff extension")
        memo_q_signals = sum(reason.startswith("MemoQ") for reason in reasons)
        return Detection(
            "mqxliff", memo_q_signals >= 1, "high" if memo_q_signals else "medium", tuple(reasons)
        )

    def inspect_path(self, path: Path) -> InspectionReport:
        return self.inspect_bytes(path.read_bytes())

    def inspect_bytes(self, data: bytes) -> InspectionReport:
        root = _parse_xml(data)
        return _build_inspection(root)

    def extract_path(self, path: Path) -> MQXLIFFExtraction:
        data = path.read_bytes()
        artifact = ArtifactRef(path=path, sha256=sha256(data).hexdigest(), size_bytes=len(data))
        return self.extract_bytes(data, artifact)

    def extract_bytes(self, data: bytes, artifact: ArtifactRef | None = None) -> MQXLIFFExtraction:
        parse_started = perf_counter()
        root = _parse_xml(data)
        _assert_supported_root(root)
        parsed_seconds = perf_counter() - parse_started
        extract_started = perf_counter()
        inspection = _build_inspection(root)
        file_element = _first_file(root)
        language_pair = LanguagePair(
            source=file_element.get("source-language", ""),
            target=file_element.get("target-language", ""),
        )
        encoding = root.getroottree().docinfo.encoding or "UTF-8"
        xml_units = tuple(root.xpath(".//x:trans-unit", namespaces=_NS))
        structures = locate_unit_structures(data)
        if len(structures) != len(xml_units):
            raise ExtractionError(
                "lexical trans-unit structures do not match parsed trans-unit count"
            )
        units: list[TranslationUnit] = []
        templates: list[TargetTemplate] = []
        for order, xml_unit in enumerate(xml_units):
            structure = structures[order]
            external_id = xml_unit.get("id")
            if not external_id:
                raise ExtractionError(f"trans-unit at order {order} has no ID")
            source = xml_unit.find("x:source", _NS)
            if source is None:
                raise ExtractionError(f"trans-unit {external_id} has no source")
            if structure.source is None:
                raise ExtractionError(f"trans-unit {external_id} source has no lexical address")
            target = xml_unit.find("x:target", _NS)
            source_tokens, _ = _tokens_from_element(source, external_id, "source")
            source_payloads = _inline_payloads_from_element(source, source_tokens, encoding)
            if len(structure.targets) > 1:
                raise ExtractionError(f"trans-unit {external_id} has duplicate target elements")
            if target is None and structure.targets:
                raise ExtractionError(
                    f"trans-unit {external_id} target is not in the XLIFF namespace"
                )
            if target is None:
                target_tokens: tuple[Token, ...] = ()
                lifecycle = TargetLifecycle.ABSENT
                template = TargetTemplate(structure, None, {}, source_payloads, None, ())
            else:
                location = structure.targets[0] if structure.targets else None
                if location is None:
                    raise ExtractionError(f"trans-unit {external_id} target has no lexical address")
                if location.self_closing:
                    target_tokens = ()
                    payloads = {}
                    original_inner = None
                else:
                    if location.inner_start is None or location.inner_end is None:
                        raise ExtractionError(
                            f"trans-unit {external_id} target has no content address"
                        )
                    original_inner = data[location.inner_start : location.inner_end]
                    target_tokens, payloads = _tokens_from_target_fragment(
                        original_inner, target, external_id, encoding
                    )
                lifecycle = (
                    TargetLifecycle.EMPTY
                    if not target_tokens and not (target.text or "").strip()
                    else TargetLifecycle.POPULATED
                )
                template = TargetTemplate(
                    structure,
                    location,
                    payloads,
                    source_payloads,
                    original_inner,
                    tuple(sorted(target.attrib.items())),
                )
            units.append(
                TranslationUnit(
                    unit_id=f"mqxliff:{external_id}",
                    external_id=external_id,
                    language_pair=language_pair,
                    structural_kind="cat_segment",
                    order=order,
                    source_tokens=source_tokens,
                    target=TargetRevision(target_tokens, "source_artifact", lifecycle),
                    source_location=SourceLocation("mqxliff", f"trans-unit:{external_id}:target"),
                    source_fingerprint=token_fingerprint(source_tokens),
                )
            )
            templates.append(template)
        if artifact is None:
            artifact = ArtifactRef(Path("<memory>"), sha256(data).hexdigest(), len(data))
        return MQXLIFFExtraction(
            artifact=artifact,
            inspection=inspection,
            units=tuple(units),
            state=MQXLIFFAdapterState(
                tuple(templates),
                tuple(unit.get(f"{{{MEMOQ_NAMESPACE}}}segmentguid") for unit in xml_units),
                encoding,
            ),
            source_bytes=data,
            parse_seconds=parsed_seconds,
            extraction_seconds=perf_counter() - extract_started,
        )

    def render(self, extraction: MQXLIFFExtraction, units: Iterable[TranslationUnit]) -> bytes:
        return self._render_units(extraction, tuple(units))

    def render_mutations(
        self, extraction: MQXLIFFExtraction, mutations: Mapping[str, TargetMutation]
    ) -> bytes:
        replacements = []
        for unit in extraction.units:
            mutation = mutations.get(unit.unit_id)
            if mutation is None:
                replacements.append(unit)
                continue
            if mutation.external_status_policy is not ExternalStatusPolicy.PRESERVE:
                raise RenderError("only explicit PRESERVE external status policy is implemented")
            replacements.append(replace(unit, target=mutation.target))
        return self._render_units(extraction, tuple(replacements))

    def _render_units(
        self, extraction: MQXLIFFExtraction, replacements: tuple[TranslationUnit, ...]
    ) -> bytes:
        if len(replacements) != len(extraction.units):
            raise RenderError("renderer requires exactly one replacement for every extracted unit")
        patches: list[tuple[int, int, bytes]] = []
        for original, replacement, template in zip(
            extraction.units, replacements, extraction.state.target_templates, strict=True
        ):
            if (
                original.unit_id != replacement.unit_id
                or original.external_id != replacement.external_id
            ):
                raise RenderError("renderer cannot change canonical unit identity")
            if replacement.target == original.target:
                continue
            expected_tokens = (
                original.source_tokens
                if original.target.lifecycle in {TargetLifecycle.ABSENT, TargetLifecycle.EMPTY}
                else original.target.tokens
            )
            findings = _placeholder_findings(
                _inline_tokens(expected_tokens),
                _inline_tokens(replacement.target.tokens),
                original.unit_id,
                compare_occurrence_ids=original.target.lifecycle == TargetLifecycle.POPULATED,
            )
            if findings:
                raise InvalidPlaceholderStructureError(
                    f"trans-unit {original.external_id} has invalid controlled placeholders"
                )
            new_inner = _serialize_target_tokens(
                replacement.target.tokens,
                (
                    template.source_inline_payloads
                    if original.target.lifecycle in {TargetLifecycle.ABSENT, TargetLifecycle.EMPTY}
                    else template.inline_payloads
                ),
                extraction.state.encoding,
            )
            if template.target_location is None:
                source = template.structure.source
                if source is None:
                    raise RenderError(
                        f"trans-unit {original.external_id} has no source insertion address"
                    )
                target_name = _target_name_from_source(source.name)
                patches.append(
                    (source.end, source.end, _new_target_element(target_name, new_inner))
                )
            elif template.target_location.self_closing:
                location = template.target_location
                raw = extraction.source_bytes[location.start : location.end]
                patches.append(
                    (
                        location.start,
                        location.end,
                        _expand_self_closing_target(raw, location.name, new_inner),
                    )
                )
            elif (
                template.original_inner is not None
                and template.target_location.inner_start is not None
                and template.target_location.inner_end is not None
            ):
                patches.append(
                    (
                        template.target_location.inner_start,
                        template.target_location.inner_end,
                        new_inner,
                    )
                )
            else:
                raise RenderError(
                    f"trans-unit {original.external_id} has no patchable target content"
                )
        rendered = bytearray(extraction.source_bytes)
        for start, end, replacement in reversed(patches):
            rendered[start:end] = replacement
        return bytes(rendered)

    def validate_round_trip(
        self,
        original: bytes,
        rendered: bytes,
        baseline: MQXLIFFExtraction | None = None,
    ) -> ValidationResult:
        findings: list[Finding] = []
        try:
            original_extraction = (
                baseline
                if baseline is not None and baseline.source_bytes == original
                else self.extract_bytes(original)
            )
        except (MalformedArtifactError, IncompatibleArtifactError, ExtractionError) as exc:
            return ValidationResult(
                (Finding("INT-004", Severity.BLOCKER, None, f"original artifact invalid: {exc}"),)
            )
        try:
            rendered_snapshot = _validation_snapshot(rendered)
        except MalformedArtifactError as exc:
            return ValidationResult(
                (Finding("INT-004", Severity.BLOCKER, None, f"rendered XML malformed: {exc}"),)
            )
        except (IncompatibleArtifactError, ExtractionError) as exc:
            return ValidationResult(
                (Finding("INT-006", Severity.BLOCKER, None, f"rendered structure invalid: {exc}"),)
            )

        before = original_extraction.units
        after = rendered_snapshot.units
        if len(before) != len(after):
            findings.append(Finding("INT-003", Severity.BLOCKER, None, "trans-unit count changed"))
            return ValidationResult(tuple(findings))
        if original_extraction.inspection.namespaces != rendered_snapshot.inspection.namespaces:
            findings.append(
                Finding("INT-006", Severity.BLOCKER, None, "critical namespaces changed")
            )
        if (
            original_extraction.inspection.language_pair
            != rendered_snapshot.inspection.language_pair
        ):
            findings.append(
                Finding("INT-006", Severity.BLOCKER, None, "file language pair changed")
            )

        for old, new in zip(before, after, strict=True):
            if old.external_id != new.external_id:
                findings.append(
                    Finding(
                        "INT-002", Severity.BLOCKER, old.unit_id, "external trans-unit ID changed"
                    )
                )
            old_guid = original_extraction.state.segment_guids[old.order]
            new_guid = new.segment_guid
            if old_guid != new_guid:
                findings.append(
                    Finding("INT-005", Severity.BLOCKER, old.unit_id, "MemoQ segment GUID changed")
                )
            if old.source_fingerprint != new.source_fingerprint:
                findings.append(
                    Finding("INT-001", Severity.BLOCKER, old.unit_id, "source content changed")
                )
            if new.target_count != 1:
                findings.append(
                    Finding(
                        "INT-006",
                        Severity.BLOCKER,
                        old.unit_id,
                        "translation unit must have exactly one target element",
                    )
                )
            elif new.target_namespace != XLIFF_NAMESPACE:
                findings.append(
                    Finding(
                        "INT-006",
                        Severity.BLOCKER,
                        old.unit_id,
                        "target element is not in the XLIFF namespace",
                    )
                )
            template = original_extraction.state.target_templates[old.order]
            if (
                template.target_location is not None
                and new.target_attributes != template.target_attributes
            ):
                findings.append(
                    Finding(
                        "INT-006",
                        Severity.BLOCKER,
                        old.unit_id,
                        "target attributes changed outside the explicit mutation policy",
                    )
                )
            if not new.target_tokens:
                findings.append(
                    Finding("CNT-001", Severity.ERROR, old.unit_id, "target is missing or empty")
                )
            expected_tokens = (
                old.source_tokens
                if old.target.lifecycle in {TargetLifecycle.ABSENT, TargetLifecycle.EMPTY}
                else old.target.tokens
            )
            findings.extend(
                _placeholder_findings(
                    _inline_tokens(expected_tokens),
                    _inline_tokens(new.target_tokens),
                    old.unit_id,
                    compare_occurrence_ids=old.target.lifecycle == TargetLifecycle.POPULATED,
                )
            )

        try:
            _assert_non_target_bytes_equal(original, rendered, original_extraction)
        except (IncompatibleArtifactError, ExtractionError) as exc:
            findings.append(Finding("INT-006", Severity.BLOCKER, None, str(exc)))
        return ValidationResult(tuple(findings))


def _parse_xml(data: bytes) -> etree._Element:
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        recover=False,
        huge_tree=True,
        remove_blank_text=False,
    )
    try:
        return etree.fromstring(data, parser=parser)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise MalformedArtifactError(str(exc)) from exc


def _build_inspection(root: etree._Element) -> InspectionReport:
    _assert_supported_root(root)
    file_element = _first_file(root)
    units = tuple(root.xpath(".//x:trans-unit", namespaces=_NS))
    sources = [unit.find("x:source", _NS) for unit in units]
    targets = [unit.find("x:target", _NS) for unit in units]
    ids = tuple(unit.get("id") or "" for unit in units)
    warnings: list[str] = []
    if len(set(ids)) != len(ids):
        warnings.append("duplicate trans-unit IDs")
    if any(not unit_id for unit_id in ids):
        warnings.append("missing trans-unit ID")
    if any(target is None for target in targets):
        warnings.append("missing target elements require explicit target mutation")
    return InspectionReport(
        xliff_version=root.get("version"),
        language_pair=LanguagePair(
            source=file_element.get("source-language", ""),
            target=file_element.get("target-language", ""),
        ),
        unit_count=len(units),
        source_count=sum(element is not None for element in sources),
        target_count=sum(element is not None for element in targets),
        missing_target_count=sum(element is None for element in targets),
        external_ids=ids,
        memo_q_guid_count=sum(
            unit.get(f"{{{MEMOQ_NAMESPACE}}}segmentguid") is not None for unit in units
        ),
        source_inline_counts=_inline_counts(sources),
        target_inline_counts=_inline_counts(targets),
        namespaces={prefix or "": uri for prefix, uri in root.nsmap.items() if uri},
        structural_warnings=tuple(warnings),
    )


def _validation_snapshot(data: bytes) -> _ValidationSnapshot:
    """Parse rendered XML without retaining patch payloads or a second full adapter state."""

    root = _parse_xml(data)
    inspection = _build_inspection(root)
    units: list[_ValidationUnit] = []
    for xml_unit in root.xpath(".//x:trans-unit", namespaces=_NS):
        external_id = xml_unit.get("id")
        if not external_id:
            raise ExtractionError("rendered trans-unit has no ID")
        source = xml_unit.find("x:source", _NS)
        if source is None:
            raise ExtractionError(f"rendered trans-unit {external_id} has no source")
        source_tokens, _ = _tokens_from_element(source, external_id, "source")
        direct_targets = [child for child in xml_unit if etree.QName(child).localname == "target"]
        target = direct_targets[0] if len(direct_targets) == 1 else None
        target_tokens, _ = (
            _tokens_from_element(target, external_id, "target") if target is not None else ((), {})
        )
        units.append(
            _ValidationUnit(
                external_id=external_id,
                segment_guid=xml_unit.get(f"{{{MEMOQ_NAMESPACE}}}segmentguid"),
                source_fingerprint=token_fingerprint(source_tokens),
                target_tokens=target_tokens,
                target_count=len(direct_targets),
                target_namespace=(etree.QName(target).namespace if target is not None else None),
                target_attributes=(
                    tuple(sorted(target.attrib.items())) if target is not None else ()
                ),
            )
        )
    return _ValidationSnapshot(inspection, tuple(units))


def _assert_supported_root(root: etree._Element) -> None:
    if etree.QName(root).localname != "xliff" or root.nsmap.get(None) != XLIFF_NAMESPACE:
        raise IncompatibleArtifactError("expected XLIFF 1.2 default namespace")
    if root.get("version") != "1.2":
        raise IncompatibleArtifactError("only XLIFF 1.2 is supported")
    if _first_file(root).get("datatype") != "x-memoq":
        raise IncompatibleArtifactError("expected MemoQ x-memoq datatype")


def _first_file(root: etree._Element) -> etree._Element:
    file_element = root.find("x:file", _NS)
    if file_element is None:
        raise IncompatibleArtifactError("XLIFF file element is missing")
    return file_element


def _tokens_from_element(
    element: etree._Element, external_id: str, side: str
) -> tuple[tuple[Token, ...], dict[str, bytes]]:
    tokens: list[Token] = []
    payloads: dict[str, bytes] = {}
    _append_text(tokens, element.text)
    for position, child in enumerate(element):
        kind = etree.QName(child).localname
        occurrence_id = f"{external_id}:{side}:{position}"
        pair_id = _pair_id(child) if kind in {"bpt", "ept"} else None
        tokens.append(InlineToken(occurrence_id, kind, pair_id))
        _append_text(tokens, child.tail)
    return tuple(tokens), payloads


def _tokens_from_target_fragment(
    fragment: bytes, target: etree._Element, external_id: str, encoding: str
) -> tuple[tuple[Token, ...], dict[str, bytes]]:
    atoms = _split_fragment(fragment)
    expected_children = list(target)
    element_atoms = [atom for atom in atoms if atom[0] == "element"]
    if len(element_atoms) != len(expected_children):
        raise ExtractionError("lexical target children do not match parsed XML children")
    tokens: list[Token] = []
    payloads: dict[str, bytes] = {}
    child_position = 0
    for atom_type, raw in atoms:
        if atom_type == "text":
            _append_text(tokens, _decode_text(raw, encoding))
            continue
        child = expected_children[child_position]
        kind = etree.QName(child).localname
        occurrence_id = f"{external_id}:target:{child_position}"
        pair_id = _pair_id(child) if kind in {"bpt", "ept"} else None
        tokens.append(InlineToken(occurrence_id, kind, pair_id))
        payloads[occurrence_id] = raw
        child_position += 1
    return tuple(tokens), payloads


def _split_fragment(fragment: bytes) -> tuple[tuple[str, bytes], ...]:
    """Split target inner XML into text and direct-child raw element atoms."""

    atoms: list[tuple[str, bytes]] = []
    text_start = 0
    element_start: int | None = None
    depth = 0
    for token in scan_markup(fragment):
        if token.kind in {"comment", "cdata", "pi", "declaration"}:
            if depth == 0:
                raise ExtractionError("non-element markup in target content is unsupported")
            continue
        if token.kind == "start":
            if depth == 0:
                if text_start < token.start:
                    atoms.append(("text", fragment[text_start : token.start]))
                if token.self_closing:
                    atoms.append(("element", fragment[token.start : token.end]))
                    text_start = token.end
                    continue
                element_start = token.start
            depth += 1
            continue
        depth -= 1
        if depth < 0:
            raise ExtractionError("target fragment has unmatched XML end tag")
        if depth == 0:
            if element_start is None:
                raise ExtractionError("target fragment element span is missing")
            atoms.append(("element", fragment[element_start : token.end]))
            text_start = token.end
            element_start = None
    if depth != 0:
        raise ExtractionError("target fragment has unclosed XML child")
    if text_start < len(fragment):
        atoms.append(("text", fragment[text_start:]))
    return tuple(atoms)


def _decode_text(raw: bytes, encoding: str) -> str:
    if not raw:
        return ""
    try:
        text = raw.decode(encoding)
        wrapper = etree.fromstring(
            f"<root>{text}</root>".encode(), parser=etree.XMLParser(resolve_entities=False)
        )
    except (LookupError, UnicodeDecodeError, etree.XMLSyntaxError) as exc:
        raise ExtractionError(f"invalid target text fragment: {exc}") from exc
    return wrapper.text or ""


def _append_text(tokens: list[Token], value: str | None) -> None:
    if value:
        tokens.append(TextToken(value))


def _pair_id(element: etree._Element) -> str | None:
    """XLIFF pairs by ``rid`` when present; ``id`` is only an occurrence identity."""

    return element.get("rid") or element.get("id")


def _inline_tokens(tokens: tuple[Token, ...]) -> tuple[InlineToken, ...]:
    return tuple(token for token in tokens if isinstance(token, InlineToken))


def _placeholder_findings(
    expected: tuple[InlineToken, ...],
    actual: tuple[InlineToken, ...],
    subject_id: str,
    *,
    compare_occurrence_ids: bool = True,
) -> list[Finding]:
    findings: list[Finding] = []
    if compare_occurrence_ids:
        expected_count = Counter(token.occurrence_id for token in expected)
        actual_count = Counter(token.occurrence_id for token in actual)
    else:
        expected_count = Counter(_inline_signature(expected))
        actual_count = Counter(_inline_signature(actual))
    if expected_count != actual_count:
        findings.append(
            Finding("TAG-001", Severity.BLOCKER, subject_id, "protected placeholder parity changed")
        )
        return findings
    if compare_occurrence_ids and (expected != actual):
        findings.append(
            Finding(
                "TAG-002",
                Severity.BLOCKER,
                subject_id,
                "protected placeholder order/topology changed",
            )
        )
        return findings
    if not compare_occurrence_ids and _inline_signature(expected) != _inline_signature(actual):
        findings.append(
            Finding(
                "TAG-002",
                Severity.BLOCKER,
                subject_id,
                "protected placeholder order/topology changed",
            )
        )
        return findings
    if _pair_topology_errors(actual):
        findings.append(
            Finding(
                "TAG-002",
                Severity.BLOCKER,
                subject_id,
                "paired inline tags are structurally invalid",
            )
        )
    return findings


def _pair_topology_errors(tokens: tuple[InlineToken, ...]) -> bool:
    open_pairs: Counter[str] = Counter()
    for token in tokens:
        if token.kind == "bpt":
            if token.pair_id is None:
                return True
            open_pairs[token.pair_id] += 1
        elif token.kind == "ept":
            if token.pair_id is None or open_pairs[token.pair_id] == 0:
                return True
            open_pairs[token.pair_id] -= 1
    return bool(open_pairs.total())


def _inline_counts(elements: Iterable[etree._Element | None]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for element in elements:
        if element is not None:
            for child in element:
                counts[etree.QName(child).localname] += 1
    return dict(sorted(counts.items()))


def _inline_signature(tokens: tuple[InlineToken, ...]) -> tuple[tuple[str, str | None], ...]:
    return tuple((token.kind, token.pair_id) for token in tokens)


def _inline_payloads_from_element(
    element: etree._Element, tokens: tuple[Token, ...], encoding: str
) -> dict[str, bytes]:
    placeholders = _inline_tokens(tokens)
    children = list(element)
    if len(placeholders) != len(children):
        raise ExtractionError("source inline tokens do not match direct XML children")
    return {
        token.occurrence_id: etree.tostring(child, encoding=encoding, with_tail=False)
        for token, child in zip(placeholders, children, strict=True)
    }


def _serialize_target_tokens(
    tokens: tuple[Token, ...], payloads: Mapping[str, bytes], encoding: str
) -> bytes:
    chunks: list[bytes] = []
    for token in tokens:
        if isinstance(token, TextToken):
            chunks.append(escape(token.text).encode(encoding))
        else:
            try:
                chunks.append(payloads[token.occurrence_id])
            except KeyError as exc:
                raise RenderError(f"unknown inline payload {token.occurrence_id}") from exc
    return b"".join(chunks)


def _target_name_from_source(source_name: str) -> str:
    prefix, separator, _ = source_name.rpartition(":")
    return f"{prefix}{separator}target" if separator else "target"


def _new_target_element(target_name: str, inner: bytes) -> bytes:
    return (
        b"<"
        + target_name.encode("ascii")
        + b">"
        + inner
        + b"</"
        + target_name.encode("ascii")
        + b">"
    )


def _expand_self_closing_target(raw: bytes, target_name: str, inner: bytes) -> bytes:
    slash = raw.rfind(b"/")
    if slash < 0:
        raise RenderError("self-closing target start tag has no closing slash")
    open_tag = raw[:slash] + raw[slash + 1 :]
    return open_tag + inner + b"</" + target_name.encode("ascii") + b">"


def _assert_non_target_bytes_equal(
    original: bytes, rendered: bytes, extraction: MQXLIFFExtraction
) -> None:
    """Allow only target inner edits, self-closing expansion, or source-adjacent insertion."""

    rendered_structures = locate_unit_structures(rendered)
    if len(rendered_structures) != len(extraction.units):
        raise ExtractionError("lexical trans-unit count changed")
    original_cursor = 0
    rendered_cursor = 0
    for original_unit, template, after in zip(
        extraction.units,
        extraction.state.target_templates,
        rendered_structures,
        strict=True,
    ):
        if len(after.targets) > 1:
            raise ExtractionError(
                f"trans-unit {original_unit.external_id} has duplicate target elements"
            )
        before_target = template.target_location
        after_target = after.targets[0] if after.targets else None
        if before_target is None:
            if after_target is None:
                continue
            source = template.structure.source
            if source is None or after_target.start != source.end:
                raise ExtractionError("new target was not inserted immediately after source")
            before_start = before_end = source.end
            after_start, after_end = after_target.start, after_target.end
        elif before_target.self_closing:
            if after_target is None:
                raise ExtractionError("existing target element was removed")
            before_start, before_end = before_target.start, before_target.end
            after_start, after_end = after_target.start, after_target.end
        else:
            if after_target is None or after_target.self_closing:
                raise ExtractionError("existing target element was removed or collapsed")
            if (
                before_target.inner_start is None
                or before_target.inner_end is None
                or after_target.inner_start is None
                or after_target.inner_end is None
            ):
                raise ExtractionError("target content has no lexical address")
            before_start, before_end = before_target.inner_start, before_target.inner_end
            after_start, after_end = after_target.inner_start, after_target.inner_end
        if original[original_cursor:before_start] != rendered[rendered_cursor:after_start]:
            raise ExtractionError("bytes outside allowed target mutation changed")
        original_cursor = before_end
        rendered_cursor = after_end
    if original[original_cursor:] != rendered[rendered_cursor:]:
        raise ExtractionError("bytes outside allowed target mutation changed")
