"""Narrow provider-independent contract for structured translation batches."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from translink.core.models import LanguagePair, Token


@dataclass(frozen=True, slots=True)
class RequiredTerm:
    term_id: str
    source: str
    target: str
    scope: str


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    structured_output: bool = True
    usage_reporting: bool = True
    max_units_per_batch: int = 100


@dataclass(frozen=True, slots=True)
class SegmentRequest:
    unit_id: str
    source_tokens: tuple[Token, ...]
    protected_tokens: tuple[Token, ...]
    seed_tokens: tuple[Token, ...]


@dataclass(frozen=True, slots=True)
class TranslationBatchRequest:
    request_id: str
    batch_id: str
    language_pair: LanguagePair
    segments: tuple[SegmentRequest, ...]
    context: tuple[str, ...]
    route_revision: str
    schema_revision: str
    constraints_revision: str = "none"
    required_terms: tuple[RequiredTerm, ...] = ()
    prompt_revision: str = "translation_prompt_v1"


@dataclass(frozen=True, slots=True)
class SegmentResponse:
    unit_id: str
    target_tokens: tuple[Token, ...]
    flags: tuple[str, ...] = ()
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class BatchUsage:
    estimated_input_tokens: int
    estimated_output_tokens: int
    reported_input_tokens: int | None = None
    reported_output_tokens: int | None = None
    estimated_cost: float = 0.0
    actual_cost: float | None = 0.0
    currency: str = "USD"
    pricing_revision: str = "mock-zero-v1"


@dataclass(frozen=True, slots=True)
class TranslationBatchResponse:
    request_id: str
    batch_id: str
    results: tuple[SegmentResponse, ...]
    usage: BatchUsage
    provider_metadata: dict[str, str]


class TranslationProvider(Protocol):
    provider_id: str
    capabilities: ProviderCapabilities

    def translate(self, request: TranslationBatchRequest) -> TranslationBatchResponse: ...


@dataclass(frozen=True, slots=True)
class Route:
    route_id: str
    revision: str
    provider: TranslationProvider


class ModelRouter:
    """Selects one named route; escalation is workflow policy, not provider branching."""

    def __init__(self, routes: dict[str, Route]) -> None:
        self._routes = dict(routes)

    def resolve(self, route_id: str) -> Route:
        try:
            return self._routes[route_id]
        except KeyError as exc:
            raise ValueError(f"unknown translation route {route_id}") from exc
