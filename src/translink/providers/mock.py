"""Deterministic provider implementation used to test the real provider contract."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Literal

from translink.core.errors import ProviderTimeout, ProviderUnavailable
from translink.core.models import TextToken, Token
from translink.providers.contract import (
    BatchUsage,
    ProviderCapabilities,
    SegmentResponse,
    TranslationBatchRequest,
    TranslationBatchResponse,
)

MockProviderMode = Literal[
    "identity",
    "source_identity",
    "marker",
    "fail_once",
    "malformed",
    "partial",
    "duplicate",
    "placeholder_removed",
    "timeout",
    "term_obey",
    "term_violation",
    "literal_removed",
    "literal_invented",
    "literal_duplicated",
    "literal_changed",
    "literal_malformed",
    "numeric_locale",
    "numeric_mutated",
]


class MockProvider:
    provider_id = "mock"
    capabilities = ProviderCapabilities()

    def __init__(
        self, mode: MockProviderMode = "identity", *, fail_batch_ids: set[str] | None = None
    ) -> None:
        self.mode = mode
        self.fail_batch_ids = fail_batch_ids or set()
        self.invocations: list[str] = []
        self.requests: list[TranslationBatchRequest] = []
        self._failed: set[str] = set()

    def translate(self, request: TranslationBatchRequest) -> TranslationBatchResponse:
        self.invocations.append(request.batch_id)
        self.requests.append(request)
        if self.mode == "timeout":
            raise ProviderTimeout("deterministic timeout simulation")
        if self.mode == "fail_once" and (
            not self.fail_batch_ids or request.batch_id in self.fail_batch_ids
        ):
            if request.batch_id not in self._failed:
                self._failed.add(request.batch_id)
                raise ProviderUnavailable("deterministic transient failure")
        results = tuple(self._result(segment, request) for segment in request.segments)
        if self.mode == "partial":
            results = results[:-1]
        elif self.mode == "duplicate" and results:
            results = (*results, results[0])
        elif self.mode == "placeholder_removed" and results:
            results = (
                replace(
                    results[0],
                    target_tokens=tuple(
                        token
                        for token in results[0].target_tokens
                        if not hasattr(token, "occurrence_id")
                    ),
                ),
                *results[1:],
            )
        elif self.mode == "malformed" and results:
            results = (replace(results[0], unit_id="unknown-unit", target_tokens=()), *results[1:])
        usage = BatchUsage(
            estimated_input_tokens=sum(
                _estimate(segment.source_tokens) for segment in request.segments
            ),
            estimated_output_tokens=sum(_estimate(result.target_tokens) for result in results),
            reported_input_tokens=sum(
                _estimate(segment.source_tokens) for segment in request.segments
            ),
            reported_output_tokens=sum(_estimate(result.target_tokens) for result in results),
        )
        return TranslationBatchResponse(
            request.request_id, request.batch_id, results, usage, {"mode": self.mode}
        )

    def _result(self, segment, request: TranslationBatchRequest) -> SegmentResponse:
        tokens = segment.seed_tokens
        if self.mode == "source_identity":
            tokens = _source_text_with_protected_inline(
                segment.source_tokens, segment.protected_tokens
            )
        elif self.mode == "marker":
            tokens = _marker(segment.unit_id, tokens)
        elif self.mode == "term_obey":
            for term in request.required_terms:
                tokens = _replace_text(tokens, term.source, term.target)
        elif self.mode == "term_violation":
            tokens = _replace_text(tokens, "ОКУ", "expected credit losses")
        elif self.mode == "literal_removed":
            tokens = _replace_pattern(tokens, r"\[\[TL_LITERAL:\d+\]\]", "")
        elif self.mode == "literal_invented":
            tokens = (*tokens, TextToken(" [[TL_LITERAL:999]]"))
        elif self.mode == "literal_duplicated":
            tokens = _replace_pattern(
                tokens,
                r"(\[\[TL_LITERAL:\d+\]\])",
                r"\1 \1",
            )
        elif self.mode == "literal_changed":
            tokens = _replace_pattern(tokens, r"\[\[TL_LITERAL:\d+\]\]", "[[TL_LITERAL:77]]")
        elif self.mode == "literal_malformed":
            tokens = _replace_pattern(tokens, r"\[\[TL_LITERAL:\d+\]\]", "[[TL_LITERAL:x]]")
        elif self.mode == "numeric_locale":
            tokens = _replace_text(tokens, "15 709", "15,709")
        elif self.mode == "numeric_mutated":
            tokens = _replace_text(tokens, "15 709", "15,790")
        return SegmentResponse(segment.unit_id, tokens)


def _marker(_unit_id: str, tokens: tuple[Token, ...]) -> tuple[Token, ...]:
    for index, token in enumerate(tokens):
        if isinstance(token, TextToken):
            result = list(tokens)
            result[index] = TextToken(f"[MOCK] {token.text}")
            return tuple(result)
    return (TextToken("[MOCK] "), *tokens)


def _estimate(tokens: tuple[Token, ...]) -> int:
    return max(
        1, sum(len(token.text) if isinstance(token, TextToken) else 4 for token in tokens) // 4
    )


def _replace_text(tokens: tuple[Token, ...], source: str, target: str) -> tuple[Token, ...]:
    return tuple(
        TextToken(token.text.replace(source, target)) if isinstance(token, TextToken) else token
        for token in tokens
    )


def _replace_pattern(tokens: tuple[Token, ...], pattern: str, target: str) -> tuple[Token, ...]:
    return tuple(
        TextToken(re.sub(pattern, target, token.text)) if isinstance(token, TextToken) else token
        for token in tokens
    )


def _source_text_with_protected_inline(
    source: tuple[Token, ...], protected: tuple[Token, ...]
) -> tuple[Token, ...]:
    """Test-only source identity while retaining the adapter-owned target inline shell."""
    source_text = "".join(token.text for token in source if isinstance(token, TextToken))
    result: list[Token] = []
    inserted = False
    for token in protected:
        if isinstance(token, TextToken):
            result.append(TextToken(source_text if not inserted else ""))
            inserted = True
        else:
            result.append(token)
    if not inserted:
        result.append(TextToken(source_text))
    return tuple(result)
