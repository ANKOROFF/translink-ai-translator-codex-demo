"""Deterministic production safeguards, intentionally narrower than linguistic QA."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from translink.core.models import TextToken, Token
from translink.terminology import TermMatch


class Severity(StrEnum):
    BLOCKING = "BLOCKING"
    REVIEW = "REVIEW"
    INFO = "INFO"


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    severity: Severity
    detail: str


_NUMBER = re.compile(
    r"\d{1,3} \d{3}(?: ?\d{3})*(?:[,.]\d+)?"
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?"
    r"|\d{1,3}(?:\.\d{3})+(?:,\d+)?"
    r"|\d+(?:[,.]\d+)?"
)
_LITERAL = re.compile(r"(?:ОРНЗ\s*\d{6,}|№\s*\d+[\-–][А-ЯA-Z]|\b[А-ЯA-Z]\d{1,3}\b|\b\d{8,}\b)")
_LITERAL_MARKER = re.compile(r"\[\[TL_LITERAL:(\d+)\]\]")
_DATE = re.compile(
    r"\b(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+(\d{4})(?:\s*г\.?)?(?!\d)",
    re.I,
)
_EN_DATE = re.compile(r"\b(?:([A-Za-z]+)\s+(\d{1,2}),?|(\d{1,2})\s+([A-Za-z]+),?)\s+(\d{4})\b")
_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


def protect_literals(source: str) -> tuple[str, tuple[str, ...]]:
    values = tuple(match.group(0) for match in _LITERAL.finditer(source))
    masked = source
    for index, value in enumerate(values, 1):
        masked = masked.replace(value, f"[[TL_LITERAL:{index}]]", 1)
    return masked, values


def restore_literals(target: str, literals: tuple[str, ...]) -> tuple[str, tuple[Finding, ...]]:
    findings: list[Finding] = []
    for index, value in enumerate(literals, 1):
        marker = f"[[TL_LITERAL:{index}]]"
        if target.count(marker) != 1:
            findings.append(Finding("LIT-001 PROTECTED_LITERAL", Severity.BLOCKING, marker))
        target = target.replace(marker, value)
    expected = {str(index) for index in range(1, len(literals) + 1)}
    actual = {match.group(1) for match in _LITERAL_MARKER.finditer(target)}
    if actual - expected:
        findings.append(Finding("LIT-002 INVENTED_LITERAL", Severity.BLOCKING, "unknown marker"))
    residual = _LITERAL_MARKER.sub("", target)
    if "[[TL_LITERAL" in residual:
        findings.append(Finding("LIT-003 MALFORMED_LITERAL", Severity.BLOCKING, "malformed marker"))
    return target, tuple(findings)


def protect_literal_tokens(tokens: tuple[Token, ...]) -> tuple[tuple[Token, ...], tuple[str, ...]]:
    """Mask strongly evidenced literals while retaining CAT inline tokens separately."""
    literals: list[str] = []
    masked: list[Token] = []
    for token in tokens:
        if not isinstance(token, TextToken):
            masked.append(token)
            continue

        def replace(match: re.Match[str]) -> str:
            literals.append(match.group(0))
            return f"[[TL_LITERAL:{len(literals)}]]"

        masked.append(TextToken(_LITERAL.sub(replace, token.text)))
    return tuple(masked), tuple(literals)


def mask_known_literal_tokens(
    tokens: tuple[Token, ...], literals: tuple[str, ...]
) -> tuple[Token, ...]:
    """Apply a source-derived literal map to a target seed.

    Exact source spelling is preferred.  For the two strongly evidenced identifier
    classes, a seed may already contain a localized prefix/suffix while retaining the
    immutable numeric core (for example ``PRN 22006014805``).  In that case the whole
    identifier is replaced by the source marker; the provider never reconstructs it.
    """
    masked: list[Token] = []
    for token in tokens:
        if not isinstance(token, TextToken):
            masked.append(token)
            continue
        value = token.text
        for index, literal in enumerate(literals, 1):
            marker = f"[[TL_LITERAL:{index}]]"
            if literal in value:
                value = value.replace(literal, marker)
                continue
            long_number = re.search(r"\d{8,}", literal)
            if long_number:
                number = re.escape(long_number.group(0))
                value = re.sub(rf"(?:\b[A-ZА-Я]{{2,10}}\s+)?{number}", marker, value, count=1)
                continue
            document_number = re.fullmatch(r"№\s*(\d+)[\-–]([А-ЯA-Z])", literal)
            if document_number:
                number, _suffix = document_number.groups()
                value = re.sub(
                    rf"(?:№|No\.?)\s*{re.escape(number)}[\-–][A-Za-zА-Яа-я]",
                    marker,
                    value,
                    count=1,
                )
                continue
            if re.fullmatch(r"[А-ЯA-Z]\d{1,3}", literal):
                value = re.sub(r"\b[А-ЯA-Z]\d{1,3}\b", marker, value, count=1)
        masked.append(TextToken(value))
    return tuple(masked)


def restore_literal_tokens(
    tokens: tuple[Token, ...], literals: tuple[str, ...]
) -> tuple[tuple[Token, ...], tuple[Finding, ...]]:
    text = "".join(token.text for token in tokens if isinstance(token, TextToken))
    _, findings = restore_literals(text, literals)
    restored: list[Token] = []
    for token in tokens:
        if not isinstance(token, TextToken):
            restored.append(token)
            continue
        value = token.text
        for index, literal in enumerate(literals, 1):
            value = value.replace(f"[[TL_LITERAL:{index}]]", literal)
        restored.append(TextToken(value))
    return tuple(restored), findings


def numbers_equivalent(source: str, target: str) -> bool:
    return _numbers(source) == _numbers(target)


def _numbers(value: str) -> Counter[str]:
    normalized = []
    value = re.sub(r"\s+", " ", value.replace("\u00a0", " ").replace("\u202f", " "))
    for raw in _NUMBER.findall(value):
        compact = raw.replace(" ", "")
        if " " in raw:
            compact = compact.replace(",", ".")
        elif "," in compact and "." in compact:
            decimal = max(compact.rfind(","), compact.rfind("."))
            compact = (
                compact[:decimal].replace(",", "").replace(".", "") + "." + compact[decimal + 1 :]
            )
        elif re.fullmatch(r"\d{1,3}(?:[,\.]\d{3})+", compact):
            compact = compact.replace(",", "").replace(".", "")
        else:
            compact = compact.replace(",", ".")
        normalized.append(compact)
    return Counter(normalized)


def is_pass_through(source: str) -> bool:
    return bool(source.strip()) and bool(re.fullmatch(r"[\d\s,.-]+|[-–—•*/()]+", source.strip()))


def dates_equivalent(source: str, target: str) -> bool:
    """Only explicit Russian date ↔ English month-name forms; unknown forms need review."""
    source_match = _DATE.search(source)
    target_source_locale = _DATE.search(target)
    target_match = _EN_DATE.search(target)
    if source_match and target_source_locale:
        source_day, source_month, source_year = source_match.groups()
        target_day, target_month, target_year = target_source_locale.groups()
        return (
            int(source_day),
            _MONTHS[source_month.casefold()],
            int(source_year),
        ) == (
            int(target_day),
            _MONTHS[target_month.casefold()],
            int(target_year),
        )
    if not source_match or not target_match:
        return source_match is None and target_match is None
    day, month, year = source_match.groups()
    first_month, first_day, last_day, last_month, target_year = target_match.groups()
    return (int(day), _MONTHS[month.casefold()], int(year)) == (
        int(first_day or last_day),
        _MONTHS[(first_month or last_month).casefold()],
        int(target_year),
    )


def terminology_findings(target: str, matches: tuple[TermMatch, ...]) -> tuple[Finding, ...]:
    return tuple(
        Finding("TERM-001 REQUIRED_MISSING", Severity.BLOCKING, match.term.term_id)
        for match in matches
        if match.term.approved_target.casefold() not in target.casefold()
    )


def production_findings(
    source: str, target: str, matches: tuple[TermMatch, ...]
) -> tuple[Finding, ...]:
    findings = list(terminology_findings(target, matches))
    if not numbers_equivalent(source, target):
        findings.append(
            Finding("NUM-001 VALUE_MISSING", Severity.BLOCKING, "numeric values differ")
        )
    if not dates_equivalent(source, target):
        findings.append(Finding("DATE-001 VALUE_CHANGED", Severity.BLOCKING, "date values differ"))
    return tuple(findings)
