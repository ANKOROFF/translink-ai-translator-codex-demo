"""Deterministic bounded batching; it groups CAT units without re-segmenting them."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from translink.core.models import TextToken, Token, TranslationUnit


@dataclass(frozen=True, slots=True)
class BatchPlan:
    ordinal: int
    unit_ids: tuple[str, ...]
    fingerprint: str
    estimated_tokens: int


@dataclass(frozen=True, slots=True)
class BatchPlannerConfig:
    max_units: int = 10
    max_estimated_tokens: int = 2000
    revision: str = "batch-v1"


class BatchPlanner:
    def __init__(self, config: BatchPlannerConfig | None = None) -> None:
        self.config = config or BatchPlannerConfig()

    def plan(
        self, units: tuple[TranslationUnit, ...], route_revision: str
    ) -> tuple[BatchPlan, ...]:
        plans: list[BatchPlan] = []
        current: list[TranslationUnit] = []
        current_tokens = 0
        for unit in units:
            estimate = estimate_tokens(unit.source_tokens)
            if current and (
                len(current) >= self.config.max_units
                or current_tokens + estimate > self.config.max_estimated_tokens
            ):
                plans.append(self._plan(len(plans), current, current_tokens, route_revision))
                current, current_tokens = [], 0
            current.append(unit)
            current_tokens += estimate
        if current:
            plans.append(self._plan(len(plans), current, current_tokens, route_revision))
        return tuple(plans)

    def _plan(
        self, ordinal: int, units: list[TranslationUnit], estimate: int, route_revision: str
    ) -> BatchPlan:
        material = "\x1f".join(
            (
                self.config.revision,
                route_revision,
                *(unit.unit_id + ":" + unit.source_fingerprint for unit in units),
            )
        )
        return BatchPlan(
            ordinal,
            tuple(unit.unit_id for unit in units),
            sha256(material.encode()).hexdigest(),
            estimate,
        )


def estimate_tokens(tokens: tuple[Token, ...]) -> int:
    """Stable approximation: one token per four text characters, inline token costs four."""
    return max(
        1, sum(len(token.text) if isinstance(token, TextToken) else 4 for token in tokens) // 4
    )
