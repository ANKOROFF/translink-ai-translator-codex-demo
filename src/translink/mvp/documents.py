"""Small, honest document adapters used by the local MVP shell.

These adapters deliberately keep format-specific reconstruction state private.
They provide a bounded Level-1 experience, not a universal document model.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from translink.core.errors import UnsupportedArtifactError


@dataclass(frozen=True, slots=True)
class MvpUnit:
    unit_id: str
    source: str
    location: str
    kind: str = "paragraph"


@dataclass(slots=True)
class MvpDocument:
    adapter_id: str
    units: tuple[MvpUnit, ...]
    warnings: list[str] = field(default_factory=list)
    state: object | None = None


class MvpAdapter(Protocol):
    adapter_id: str

    def extract(self, path: Path) -> MvpDocument: ...

    def render(self, document: MvpDocument, targets: dict[str, str], destination: Path) -> None: ...


def detect_adapter(path: Path, *, ocr_available: bool = False) -> MvpAdapter:
    suffix = path.suffix.casefold()
    mapping: dict[str, MvpAdapter] = {
        ".txt": TextAdapter(),
        ".csv": CsvAdapter(),
        ".xlsx": XlsxAdapter(),
        ".docx": DocxAdapter(),
        ".pdf": PdfAdapter(ocr_available=ocr_available),
    }
    if suffix not in mapping:
        raise UnsupportedArtifactError(f"MVP does not support {path.suffix or 'this file type'}")
    return mapping[suffix]


class TextAdapter:
    adapter_id = "txt"

    def extract(self, path: Path) -> MvpDocument:
        text = path.read_text(encoding="utf-8-sig")
        lines = text.splitlines(keepends=True)
        return MvpDocument(
            self.adapter_id,
            tuple(
                MvpUnit(f"line:{index}", line.rstrip("\r\n"), f"line {index}")
                for index, line in enumerate(lines, 1)
                if line.strip()
            ),
            state=lines,
        )

    def render(self, document: MvpDocument, targets: dict[str, str], destination: Path) -> None:
        lines = list(document.state or [])
        for unit in document.units:
            original = lines[int(unit.unit_id.split(":")[1]) - 1]
            ending = (
                "\r\n" if original.endswith("\r\n") else "\n" if original.endswith("\n") else ""
            )
            lines[int(unit.unit_id.split(":")[1]) - 1] = (
                targets.get(unit.unit_id, unit.source) + ending
            )
        destination.write_text("".join(lines), encoding="utf-8")


class CsvAdapter:
    adapter_id = "csv"

    def extract(self, path: Path) -> MvpDocument:
        raw = path.read_text(encoding="utf-8-sig")
        try:
            dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(raw), dialect))
        units = []
        for row_index, row in enumerate(rows, 1):
            for column_index, value in enumerate(row, 1):
                if _is_linguistic(value):
                    units.append(
                        MvpUnit(
                            f"cell:{row_index}:{column_index}",
                            value,
                            f"row {row_index}, column {column_index}",
                            "cell",
                        )
                    )
        return MvpDocument(self.adapter_id, tuple(units), state=(rows, dialect))

    def render(self, document: MvpDocument, targets: dict[str, str], destination: Path) -> None:
        rows, dialect = document.state  # type: ignore[misc]
        for unit in document.units:
            _, row, col = unit.unit_id.split(":")
            rows[int(row) - 1][int(col) - 1] = targets.get(unit.unit_id, unit.source)
        with destination.open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle, dialect=dialect).writerows(rows)


class XlsxAdapter:
    adapter_id = "xlsx"

    def extract(self, path: Path) -> MvpDocument:
        try:
            import openpyxl
        except ImportError as exc:  # pragma: no cover - packaging capability guard
            raise UnsupportedArtifactError("XLSX support is unavailable") from exc
        workbook = openpyxl.load_workbook(path, data_only=False)
        units: list[MvpUnit] = []
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows():
                for cell in row:
                    if (
                        cell.data_type != "f"
                        and isinstance(cell.value, str)
                        and _is_linguistic(cell.value)
                    ):
                        units.append(
                            MvpUnit(
                                f"{sheet.title}!{cell.coordinate}",
                                cell.value,
                                f"{sheet.title}:{cell.coordinate}",
                                "cell",
                            )
                        )
        return MvpDocument(self.adapter_id, tuple(units), state=workbook)

    def render(self, document: MvpDocument, targets: dict[str, str], destination: Path) -> None:
        workbook = document.state
        for unit in document.units:
            sheet_name, address = unit.unit_id.split("!", 1)
            workbook[sheet_name][address].value = targets.get(unit.unit_id, unit.source)
        workbook.save(destination)


class DocxAdapter:
    """DOCX Level 1: patch copied document text while retaining OOXML structures.

    A translated paragraph is written into its first text-bearing run; remaining
    runs are cleared. This preserves document parts/properties but can simplify
    mixed inline formatting, which is surfaced as a warning.
    """

    adapter_id = "docx"

    def extract(self, path: Path) -> MvpDocument:
        try:
            from docx import Document
        except ImportError as exc:  # pragma: no cover
            raise UnsupportedArtifactError("DOCX support is unavailable") from exc
        document = Document(path)
        entries: list[tuple[str, object]] = []
        units: list[MvpUnit] = []

        def add_paragraph(paragraph, location: str) -> None:
            if paragraph.text and _is_linguistic(paragraph.text):
                unit_id = f"p:{len(entries) + 1}"
                entries.append((unit_id, paragraph))
                units.append(MvpUnit(unit_id, paragraph.text, location))

        for index, paragraph in enumerate(document.paragraphs, 1):
            add_paragraph(paragraph, f"body paragraph {index}")
        for table_index, table in enumerate(document.tables, 1):
            for row_index, row in enumerate(table.rows, 1):
                for cell_index, cell in enumerate(row.cells, 1):
                    for paragraph_index, paragraph in enumerate(cell.paragraphs, 1):
                        add_paragraph(
                            paragraph,
                            f"table {table_index}, cell {row_index}:{cell_index}, paragraph {paragraph_index}",
                        )
        for section_index, section in enumerate(document.sections, 1):
            for part_name, part in (("header", section.header), ("footer", section.footer)):
                for paragraph_index, paragraph in enumerate(part.paragraphs, 1):
                    add_paragraph(
                        paragraph, f"section {section_index} {part_name} {paragraph_index}"
                    )
        warnings = []
        if any(len(getattr(paragraph, "runs", ())) > 1 for _, paragraph in entries):
            warnings.append(
                "Mixed run formatting is retained structurally but may be simplified in translated paragraphs."
            )
        return MvpDocument(self.adapter_id, tuple(units), warnings, state=(document, entries))

    def render(self, document: MvpDocument, targets: dict[str, str], destination: Path) -> None:
        word_document, entries = document.state  # type: ignore[misc]
        for unit_id, paragraph in entries:
            value = targets.get(unit_id)
            if value is None:
                continue
            if paragraph.runs:
                paragraph.runs[0].text = value
                for run in paragraph.runs[1:]:
                    run.text = ""
            else:
                paragraph.add_run(value)
        word_document.save(destination)


class PdfAdapter:
    adapter_id = "pdf"

    def __init__(self, *, ocr_available: bool = False) -> None:
        self.ocr_available = ocr_available

    def extract(self, path: Path) -> MvpDocument:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover
            raise UnsupportedArtifactError("PDF text extraction is unavailable") from exc
        reader = PdfReader(path)
        units = []
        for page_index, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if text:
                for block_index, block in enumerate(_paragraphs(text), 1):
                    if _is_linguistic(block):
                        units.append(
                            MvpUnit(
                                f"page:{page_index}:block:{block_index}",
                                block,
                                f"page {page_index}, block {block_index}",
                                "pdf_block",
                            )
                        )
        if not units:
            if self.ocr_available:
                raise UnsupportedArtifactError(
                    "OCR adapter is configured but no packaged OCR implementation is available"
                )
            raise UnsupportedArtifactError(
                "PDF has no usable text layer; install the optional OCR capability"
            )
        return MvpDocument(
            self.adapter_id,
            tuple(units),
            ["PDF input renders to DOCX; original PDF layout is not reproduced."],
        )

    def render(self, document: MvpDocument, targets: dict[str, str], destination: Path) -> None:
        try:
            from docx import Document
        except ImportError as exc:  # pragma: no cover
            raise UnsupportedArtifactError("DOCX output support is unavailable") from exc
        output = Document()
        for unit in document.units:
            output.add_paragraph(targets.get(unit.unit_id, unit.source))
        output.save(destination)


def _paragraphs(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in re.split(r"\n\s*\n|\n", text) if part.strip())


def _is_linguistic(value: str) -> bool:
    stripped = value.strip()
    if not stripped or not any(character.isalpha() for character in stripped):
        return False
    return True
