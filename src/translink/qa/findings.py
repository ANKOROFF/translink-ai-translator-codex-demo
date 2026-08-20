"""Machine-readable deterministic QA findings."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Severity(StrEnum):
    BLOCKER = "BLOCKER"
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    severity: Severity
    subject_id: str | None
    message: str


@dataclass(frozen=True, slots=True)
class ValidationResult:
    findings: tuple[Finding, ...]

    @property
    def passed(self) -> bool:
        return not any(finding.severity == Severity.BLOCKER for finding in self.findings)
