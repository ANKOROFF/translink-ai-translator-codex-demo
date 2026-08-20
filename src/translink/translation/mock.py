"""Deterministic provider-independent translator for integration tests."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Literal

from translink.core.models import TargetLifecycle, TargetRevision, TextToken, Token, TranslationUnit

MockMode = Literal["identity", "marker"]


class MockTranslator:
    """Returns existing target tokens or deterministic target-only marker text."""

    def __init__(self, mode: MockMode = "identity") -> None:
        self._mode = mode
        self.invocations: list[str] = []

    @property
    def mode(self) -> MockMode:
        return self._mode

    def translate(self, units: Iterable[TranslationUnit]) -> tuple[TranslationUnit, ...]:
        return tuple(self.translate_unit(unit) for unit in units)

    def translate_unit(self, unit: TranslationUnit) -> TranslationUnit:
        self.invocations.append(unit.unit_id)
        if self._mode == "identity":
            return unit
        tokens = _marker_tokens(
            unit.external_id,
            unit.source_tokens
            if unit.target.lifecycle in {TargetLifecycle.ABSENT, TargetLifecycle.EMPTY}
            else unit.target.tokens,
        )
        return replace(
            unit, target=TargetRevision(tokens, "mock", TargetLifecycle.MACHINE_CANDIDATE)
        )


def _marker_tokens(external_id: str, tokens: tuple[Token, ...]) -> tuple[Token, ...]:
    marker = f"[MOCK:{external_id}] "
    for index, token in enumerate(tokens):
        if isinstance(token, TextToken):
            updated = list(tokens)
            updated[index] = TextToken(marker + token.text)
            return tuple(updated)
    return (TextToken(marker), *tokens)
