"""Small portable values used by the first format adapter."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Literal


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """Immutable identity for an input artifact without copying its contents."""

    path: Path
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class LanguagePair:
    source: str
    target: str


@dataclass(frozen=True, slots=True)
class SourceLocation:
    """Opaque adapter address; core does not interpret it."""

    adapter: str
    value: str


@dataclass(frozen=True, slots=True)
class TextToken:
    text: str


@dataclass(frozen=True, slots=True)
class InlineToken:
    """A protected inline occurrence, not raw XML payload."""

    occurrence_id: str
    kind: str
    pair_id: str | None = None


type Token = TextToken | InlineToken


class TargetLifecycle(StrEnum):
    """Internal lifecycle; it is independent of CAT XML status attributes."""

    ABSENT = "absent"
    EMPTY = "empty"
    POPULATED = "populated"
    MACHINE_CANDIDATE = "machine_candidate"
    HUMAN_EDITED = "human_edited"
    APPROVED = "approved"


@dataclass(frozen=True, slots=True)
class TargetRevision:
    tokens: tuple[Token, ...]
    origin: Literal["source_artifact", "mock"]
    lifecycle: TargetLifecycle = TargetLifecycle.POPULATED


@dataclass(frozen=True, slots=True)
class TranslationUnit:
    """The unit-centric canonical record used by this vertical slice."""

    unit_id: str
    external_id: str
    language_pair: LanguagePair
    structural_kind: str
    order: int
    source_tokens: tuple[Token, ...]
    target: TargetRevision
    source_location: SourceLocation
    source_fingerprint: str


def token_fingerprint(tokens: tuple[Token, ...]) -> str:
    """Stable content fingerprint that includes protected token identity/order."""

    material: list[str] = []
    for token in tokens:
        if isinstance(token, TextToken):
            material.append(f"T:{token.text}")
        else:
            material.append(f"P:{token.occurrence_id}:{token.kind}:{token.pair_id or ''}")
    return sha256("\x1f".join(material).encode("utf-8")).hexdigest()
