"""ProxyAPI OpenAI-compatible chat-completions adapter; no workflow imports this module."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from translink.core.errors import (
    InvalidProviderResponse,
    ProviderAuthenticationError,
    ProviderRateLimited,
    ProviderRequestError,
    ProviderTimeout,
    ProviderUnavailable,
)
from translink.core.models import InlineToken, TextToken, Token
from translink.providers.contract import (
    BatchUsage,
    ProviderCapabilities,
    SegmentResponse,
    TranslationBatchRequest,
    TranslationBatchResponse,
)

DEFAULT_BASE_URL = "https://openai.api.proxyapi.ru/v1"
DEFAULT_MODEL = "openai/gpt-5.6-luna"
PROMPT_REVISION = "translation_prompt_v2_terminology"


@dataclass(frozen=True, slots=True)
class ProxyAPIConfig:
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEFAULT_BASE_URL
    connect_timeout: float = 10.0
    read_timeout: float = 45.0
    route_revision: str = "proxyapi-route-v2:translation_prompt_v2_terminology"
    structured_output: bool = True
    temperature: float | None = None

    @classmethod
    def from_environment(cls) -> ProxyAPIConfig | None:
        key = os.getenv("PROXYAPI_API_KEY")
        if not key:
            return None
        return cls(
            api_key=key,
            base_url=os.getenv("PROXYAPI_BASE_URL", DEFAULT_BASE_URL),
            model=os.getenv("PROXYAPI_MODEL", DEFAULT_MODEL),
        )


@dataclass(frozen=True, slots=True)
class _HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str]


HttpTransport = Callable[[str, bytes, dict[str, str], float], _HttpResponse]


class ProxyAPIProvider:
    """Maps the contract to one `/chat/completions` JSON-schema request path."""

    provider_id = "proxyapi"

    def __init__(self, config: ProxyAPIConfig, transport: HttpTransport | None = None) -> None:
        self.config = config
        self.capabilities = ProviderCapabilities(
            structured_output=config.structured_output,
            usage_reporting=True,
            max_units_per_batch=100,
        )
        self._transport = transport or _urllib_transport
        self.last_latency_ms: float | None = None

    def translate(self, request: TranslationBatchRequest) -> TranslationBatchResponse:
        payload = _payload(request, self.config)
        started = time.perf_counter()
        response = self._transport(
            f"{self.config.base_url.rstrip('/')}/chat/completions",
            json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            {"Authorization": f"Bearer {self.config.api_key}", "Content-Type": "application/json"},
            self.config.connect_timeout + self.config.read_timeout,
        )
        self.last_latency_ms = (time.perf_counter() - started) * 1000
        _raise_for_status(response)
        try:
            envelope = json.loads(response.body)
            content = envelope["choices"][0]["message"]["content"]
            structured = json.loads(content) if isinstance(content, str) else content
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise InvalidProviderResponse(
                "ProxyAPI response is not strict JSON structured output"
            ) from exc
        results_raw = structured.get("results") if isinstance(structured, dict) else None
        if not isinstance(results_raw, list):
            raise InvalidProviderResponse("ProxyAPI structured response lacks results list")
        expected = {segment.unit_id: segment for segment in request.segments}
        results: list[SegmentResponse] = []
        for item in results_raw:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("unit_id"), str)
                or not isinstance(item.get("target"), str)
            ):
                raise InvalidProviderResponse("ProxyAPI result schema is invalid")
            segment = expected.get(item["unit_id"])
            if segment is None:
                raise InvalidProviderResponse("ProxyAPI returned unknown unit ID")
            results.append(
                SegmentResponse(
                    item["unit_id"],
                    _decode_tokens(item["target"], segment.protected_tokens),
                    tuple(item.get("flags", ())),
                )
            )
        usage_raw = envelope.get("usage") or {}
        usage = BatchUsage(
            estimated_input_tokens=sum(
                _estimate(segment.source_tokens) for segment in request.segments
            ),
            estimated_output_tokens=sum(_estimate(result.target_tokens) for result in results),
            reported_input_tokens=_int_or_none(
                usage_raw.get("prompt_tokens") or usage_raw.get("input_tokens")
            ),
            reported_output_tokens=_int_or_none(
                usage_raw.get("completion_tokens") or usage_raw.get("output_tokens")
            ),
            actual_cost=None,
            pricing_revision="unconfigured",
        )
        metadata = {
            "model": str(envelope.get("model", self.config.model)),
            "response_id": str(envelope.get("id", "")),
        }
        return TranslationBatchResponse(
            request.request_id, request.batch_id, tuple(results), usage, metadata
        )


def _payload(request: TranslationBatchRequest, config: ProxyAPIConfig) -> dict:
    segments = [
        {
            "unit_id": segment.unit_id,
            "source": _encode_source_tokens(segment.source_tokens, segment.protected_tokens),
            "protected_placeholders": _markers(segment.protected_tokens),
        }
        for segment in request.segments
    ]
    user = {
        "source_language": request.language_pair.source,
        "target_language": request.language_pair.target,
        "segments": segments,
        "required_terms": [
            {"term_id": term.term_id, "source": term.source, "target": term.target}
            for term in request.required_terms
        ],
    }
    payload: dict = {
        "model": config.model,
        "messages": [
            {
                "role": "system",
                "content": "You are a professional document translator. Preserve meaning; omit nothing; add no commentary. Use applicable mandatory approved terms. Preserve every protected placeholder and protected literal marker exactly. Return only the required JSON with one result per unit_id.",
            },
            {
                "role": "user",
                "content": json.dumps(user, ensure_ascii=False, separators=(",", ":")),
            },
        ],
    }
    if config.temperature is not None:
        payload["temperature"] = config.temperature
    if config.structured_output:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "translation_results",
                "strict": True,
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["results"],
                    "properties": {
                        "results": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["unit_id", "target", "flags"],
                                "properties": {
                                    "unit_id": {"type": "string"},
                                    "target": {"type": "string"},
                                    "flags": {"type": "array", "items": {"type": "string"}},
                                },
                            },
                        }
                    },
                },
            },
        }
    return payload


def _encode_tokens(tokens: tuple[Token, ...]) -> str:
    return "".join(
        token.text if isinstance(token, TextToken) else _marker(token) for token in tokens
    )


def _encode_source_tokens(source: tuple[Token, ...], protected: tuple[Token, ...]) -> str:
    """Display source text with the exact placeholder IDs required in returned target."""
    protected_inline = [token for token in protected if isinstance(token, InlineToken)]
    source_inline = [token for token in source if isinstance(token, InlineToken)]
    if len(source_inline) != len(protected_inline):
        raise InvalidProviderResponse("source/protected placeholder cardinality differs")
    iterator = iter(protected_inline)
    return "".join(
        token.text if isinstance(token, TextToken) else _marker(next(iterator)) for token in source
    )


def _marker(token: InlineToken) -> str:
    return f"[[TL:{token.occurrence_id}]]"


def _markers(tokens: tuple[Token, ...]) -> list[str]:
    return [_marker(token) for token in tokens if isinstance(token, InlineToken)]


def _decode_tokens(target: str, protected: tuple[Token, ...]) -> tuple[Token, ...]:
    lookup = {_marker(token): token for token in protected if isinstance(token, InlineToken)}
    tokens: list[Token] = []
    position = 0
    while position < len(target):
        marker_start = target.find("[[TL:", position)
        if marker_start < 0:
            if target[position:]:
                tokens.append(TextToken(target[position:]))
            break
        if marker_start > position:
            tokens.append(TextToken(target[position:marker_start]))
        marker_end = target.find("]]", marker_start)
        if marker_end < 0:
            raise InvalidProviderResponse("unterminated protected placeholder")
        marker = target[marker_start : marker_end + 2]
        if marker not in lookup:
            raise InvalidProviderResponse("unknown protected placeholder")
        tokens.append(lookup[marker])
        position = marker_end + 2
    return tuple(tokens)


def _raise_for_status(response: _HttpResponse) -> None:
    if 200 <= response.status < 300:
        return
    retry = response.headers.get("Retry-After", "")
    if response.status in {401, 403}:
        raise ProviderAuthenticationError("ProxyAPI authentication rejected")
    if response.status == 429:
        raise ProviderRateLimited(f"ProxyAPI rate limited request; retry_after={retry}")
    if response.status >= 500:
        raise ProviderUnavailable(f"ProxyAPI unavailable ({response.status})")
    reason = _sanitized_provider_reason(response.body)
    raise ProviderRequestError(f"ProxyAPI request rejected ({response.status}): {reason}")


def _sanitized_provider_reason(body: bytes) -> str:
    """Expose only a short safe provider error reason, never echoed request/customer data."""
    try:
        parsed = json.loads(body)
        error = parsed.get("error", parsed) if isinstance(parsed, dict) else {}
        detail = error.get("message") if isinstance(error, dict) else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        detail = None
    if not isinstance(detail, str) or not detail or len(detail) > 200:
        return "provider returned no safe diagnostic"
    if any(
        marker in detail.casefold()
        for marker in ("authorization", "bearer", "api_key", "messages", "segments", "source")
    ):
        return "provider returned redacted diagnostic"
    return re.sub(r"\s+", " ", detail).strip()


def _urllib_transport(
    url: str, data: bytes, headers: dict[str, str], timeout: float
) -> _HttpResponse:
    try:
        with urlopen(
            Request(url, data=data, headers=headers, method="POST"), timeout=timeout
        ) as response:
            return _HttpResponse(response.status, response.read(), dict(response.headers.items()))
    except HTTPError as exc:
        return _HttpResponse(exc.code, exc.read(), dict(exc.headers.items()) if exc.headers else {})
    except TimeoutError as exc:
        raise ProviderTimeout("ProxyAPI request timed out") from exc
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise ProviderTimeout("ProxyAPI request timed out") from exc
        raise ProviderUnavailable("ProxyAPI connection unavailable") from exc


def _estimate(tokens: tuple[Token, ...]) -> int:
    return max(
        1, sum(len(token.text) if isinstance(token, TextToken) else 4 for token in tokens) // 4
    )


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) else None
