"""Small XML lexical scanner used only to locate surgical MQXLIFF mutations."""

from __future__ import annotations

from dataclasses import dataclass, field

from translink.core.errors import IncompatibleArtifactError


@dataclass(frozen=True, slots=True)
class MarkupToken:
    start: int
    end: int
    kind: str
    name: str | None = None
    self_closing: bool = False


@dataclass(frozen=True, slots=True)
class TargetSpan:
    unit_index: int
    inner_start: int
    inner_end: int


@dataclass(frozen=True, slots=True)
class ElementLocation:
    start: int
    end: int
    inner_start: int | None
    inner_end: int | None
    name: str
    self_closing: bool


@dataclass(frozen=True, slots=True)
class UnitStructure:
    unit_index: int
    source: ElementLocation | None
    targets: tuple[ElementLocation, ...]


@dataclass(slots=True)
class _Frame:
    name: str
    unit_index: int | None
    direct_kind: str | None = None
    start: int | None = None
    inner_start: int | None = None


@dataclass(slots=True)
class _UnitBuilder:
    source: ElementLocation | None = None
    targets: list[ElementLocation] = field(default_factory=list)


def local_name(name: str) -> str:
    return name.rsplit(":", maxsplit=1)[-1]


def scan_markup(data: bytes) -> tuple[MarkupToken, ...]:
    """Return XML markup token boundaries while respecting quoted attributes."""

    tokens: list[MarkupToken] = []
    position = 0
    length = len(data)
    while position < length:
        start = data.find(b"<", position)
        if start < 0:
            break
        if data.startswith(b"<!--", start):
            end = _find_required(data, b"-->", start + 4) + 3
            tokens.append(MarkupToken(start, end, "comment"))
        elif data.startswith(b"<![CDATA[", start):
            end = _find_required(data, b"]]>", start + 9) + 3
            tokens.append(MarkupToken(start, end, "cdata"))
        elif data.startswith(b"<?", start):
            end = _find_required(data, b"?>", start + 2) + 2
            tokens.append(MarkupToken(start, end, "pi"))
        elif data[start : start + 9].upper() == b"<!DOCTYPE":
            raise IncompatibleArtifactError("DOCTYPE is unsupported for MQXLIFF patching")
        elif data.startswith(b"<!", start):
            end = _tag_end(data, start + 2)
            tokens.append(MarkupToken(start, end, "declaration"))
        else:
            end = _tag_end(data, start + 1)
            body = data[start + 1 : end - 1].strip()
            is_end = body.startswith(b"/")
            name_bytes = (
                body[1:].lstrip().split(None, maxsplit=1)[0] if is_end else body.split(None, 1)[0]
            )
            if not name_bytes:
                raise IncompatibleArtifactError("XML markup without an element name")
            name = name_bytes.rstrip(b"/").decode("ascii")
            self_closing = not is_end and body.rstrip().endswith(b"/")
            tokens.append(MarkupToken(start, end, "end" if is_end else "start", name, self_closing))
        position = end
    return tuple(tokens)


def locate_unit_structures(data: bytes) -> tuple[UnitStructure, ...]:
    """Locate direct source/target elements without serializing XML."""

    frames: list[_Frame] = []
    builders: list[_UnitBuilder] = []
    next_unit_index = 0
    for token in scan_markup(data):
        if token.kind not in {"start", "end"}:
            continue
        if token.kind == "start":
            parent = frames[-1].name if frames else None
            inherited_unit = frames[-1].unit_index if frames else None
            name = token.name or ""
            is_unit = local_name(name) == "trans-unit"
            unit_index = next_unit_index if is_unit else inherited_unit
            if is_unit:
                builders.append(_UnitBuilder())
                next_unit_index += 1
            is_direct_child = parent is not None and local_name(parent) == "trans-unit"
            direct_kind = (
                local_name(name)
                if is_direct_child and local_name(name) in {"source", "target"}
                else None
            )
            frame = _Frame(name, unit_index, direct_kind, token.start, token.end)
            if token.self_closing:
                _record_self_closing(frame, token.end, builders)
            else:
                frames.append(frame)
            continue

        if not frames:
            raise IncompatibleArtifactError("unbalanced lexical XML end tag")
        frame = frames.pop()
        if frame.name != token.name:
            raise IncompatibleArtifactError("mismatched lexical XML end tag")
        if frame.direct_kind is not None:
            _record_closed(frame, token.start, token.end, builders)
    if frames:
        raise IncompatibleArtifactError("unclosed lexical XML elements")
    return tuple(
        UnitStructure(index, builder.source, tuple(builder.targets))
        for index, builder in enumerate(builders)
    )


def locate_target_spans(data: bytes) -> tuple[TargetSpan, ...]:
    """Compatibility helper for explicit non-self-closing target inner ranges."""

    spans: list[TargetSpan] = []
    for structure in locate_unit_structures(data):
        for target in structure.targets:
            if (
                not target.self_closing
                and target.inner_start is not None
                and target.inner_end is not None
            ):
                spans.append(TargetSpan(structure.unit_index, target.inner_start, target.inner_end))
    return tuple(spans)


def _record_self_closing(frame: _Frame, end: int, builders: list[_UnitBuilder]) -> None:
    if frame.direct_kind is None or frame.unit_index is None or frame.start is None:
        return
    location = ElementLocation(frame.start, end, None, None, frame.name, True)
    builder = builders[frame.unit_index]
    if frame.direct_kind == "source":
        builder.source = location
    else:
        builder.targets.append(location)


def _record_closed(frame: _Frame, end_start: int, end: int, builders: list[_UnitBuilder]) -> None:
    if frame.unit_index is None or frame.start is None or frame.inner_start is None:
        raise IncompatibleArtifactError("direct XLIFF element has no address")
    location = ElementLocation(frame.start, end, frame.inner_start, end_start, frame.name, False)
    builder = builders[frame.unit_index]
    if frame.direct_kind == "source":
        builder.source = location
    else:
        builder.targets.append(location)


def _find_required(data: bytes, needle: bytes, start: int) -> int:
    result = data.find(needle, start)
    if result < 0:
        raise IncompatibleArtifactError(f"unterminated XML {needle.decode('ascii', 'replace')}")
    return result


def _tag_end(data: bytes, start: int) -> int:
    quote: int | None = None
    for position in range(start, len(data)):
        current = data[position]
        if quote is not None:
            if current == quote:
                quote = None
        elif current in (ord('"'), ord("'")):
            quote = current
        elif current == ord(">"):
            return position + 1
    raise IncompatibleArtifactError("unterminated XML tag")
