from __future__ import annotations

import json

import pytest

from translink.core.errors import (
    InvalidProviderResponse,
    ProviderAuthenticationError,
    ProviderRateLimited,
    ProviderRequestError,
    ProviderUnavailable,
)
from translink.core.models import InlineToken, LanguagePair, TextToken
from translink.providers import ProxyAPIConfig, ProxyAPIProvider
from translink.providers.contract import ModelRouter, Route, SegmentRequest, TranslationBatchRequest
from translink.providers.proxyapi import _HttpResponse
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.workflows import MQXLIFFProviderJobWorkflow


def _request() -> TranslationBatchRequest:
    protected = InlineToken("u1:target:0", "ph")
    return TranslationBatchRequest(
        "request-1",
        "batch-1",
        LanguagePair("ru", "en"),
        (
            SegmentRequest(
                "u1",
                (TextToken("Скорость "), protected, TextToken(" 10 км/ч")),
                (protected,),
                (TextToken("Seed "), protected),
            ),
            SegmentRequest("u2", (TextToken("Valve."),), (), (TextToken("Valve."),)),
        ),
        (),
        "route-v1",
        "translation_prompt_v1",
    )


def _provider(response: _HttpResponse, captured: dict | None = None) -> ProxyAPIProvider:
    def transport(url, data, headers, timeout):
        if captured is not None:
            captured.update(url=url, data=data, headers=headers, timeout=timeout)
        return response

    return ProxyAPIProvider(
        ProxyAPIConfig("SUPER_SECRET_TEST_KEY_123", model="test/model"), transport
    )


def _success() -> _HttpResponse:
    body = {
        "id": "resp-1",
        "model": "test/model",
        "usage": {"prompt_tokens": 12, "completion_tokens": 8},
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "results": [
                                {
                                    "unit_id": "u1",
                                    "target": "Готово [[TL:u1:target:0]]",
                                    "flags": [],
                                },
                                {"unit_id": "u2", "target": "Клапан.", "flags": []},
                            ]
                        }
                    )
                }
            }
        ],
    }
    return _HttpResponse(200, json.dumps(body).encode(), {})


def test_success_maps_strict_json_usage_and_redacts_key() -> None:
    captured: dict = {}
    provider = _provider(_success(), captured)
    result = provider.translate(_request())
    assert [item.unit_id for item in result.results] == ["u1", "u2"]
    assert result.usage.reported_input_tokens == 12
    assert result.usage.reported_output_tokens == 8
    assert result.provider_metadata["response_id"] == "resp-1"
    assert b"SUPER_SECRET_TEST_KEY_123" not in captured["data"]
    assert "SUPER_SECRET_TEST_KEY_123" not in str(result)


def test_default_request_omits_temperature_and_keeps_json_schema() -> None:
    captured: dict = {}
    _provider(_success(), captured).translate(_request())
    payload = json.loads(captured["data"])
    assert "temperature" not in payload
    assert payload["response_format"]["type"] == "json_schema"


def test_explicit_provider_temperature_is_sent() -> None:
    captured: dict = {}
    provider = ProxyAPIProvider(
        ProxyAPIConfig("SUPER_SECRET_TEST_KEY_123", model="test/model", temperature=0.2),
        lambda url, data, headers, timeout: captured.update(data=data) or _success(),
    )
    provider.translate(_request())
    assert json.loads(captured["data"])["temperature"] == 0.2


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ProviderAuthenticationError),
        (429, ProviderRateLimited),
        (500, ProviderUnavailable),
        (400, ProviderRequestError),
    ],
)
def test_http_errors_are_normalized(status: int, error) -> None:
    provider = _provider(_HttpResponse(status, b'{"error":"x"}', {"Retry-After": "1"}))
    with pytest.raises(error) as raised:
        provider.translate(_request())
    assert "SUPER_SECRET_TEST_KEY_123" not in str(raised.value)


def test_http_400_includes_bounded_redacted_provider_reason() -> None:
    body = b'{"error":{"message":"Unsupported value: \'temperature\'"}}'
    with pytest.raises(ProviderRequestError, match="Unsupported value") as raised:
        _provider(_HttpResponse(400, body, {})).translate(_request())
    assert "SUPER_SECRET_TEST_KEY_123" not in str(raised.value)
    unsafe = b'{"error":{"message":"source: customer payload should never be surfaced"}}'
    with pytest.raises(ProviderRequestError, match="redacted"):
        _provider(_HttpResponse(400, unsafe, {})).translate(_request())


@pytest.mark.parametrize(
    "body", [b"not-json", b'{"choices":[{"message":{"content":"```json {} ```"}}]}']
)
def test_non_strict_json_is_rejected(body: bytes) -> None:
    with pytest.raises(InvalidProviderResponse):
        _provider(_HttpResponse(200, body, {})).translate(_request())


def test_unknown_or_unterminated_placeholder_is_rejected() -> None:
    body = _success().body.replace(b"[[TL:u1:target:0]]", b"[[TL:invented]]")
    with pytest.raises(InvalidProviderResponse):
        _provider(_HttpResponse(200, body, {})).translate(_request())


def test_configuration_reads_environment_without_env_loader(monkeypatch) -> None:
    monkeypatch.delenv("PROXYAPI_API_KEY", raising=False)
    assert ProxyAPIConfig.from_environment() is None
    monkeypatch.setenv("PROXYAPI_API_KEY", "not-printed")
    monkeypatch.setenv("PROXYAPI_MODEL", "other/model")
    assert ProxyAPIConfig.from_environment().model == "other/model"


@pytest.mark.network
@pytest.mark.proxyapi
def test_synthetic_proxyapi_network_smoke(tmp_path) -> None:
    config = ProxyAPIConfig.from_environment()
    if config is None:
        pytest.skip("PROXYAPI_API_KEY is not present")
    provider = ProxyAPIProvider(config)
    source = tmp_path / "synthetic.mqxliff"
    source.write_text(
        '<?xml version="1.0"?><xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2" xmlns:mq="MQXliff"><file source-language="ru" target-language="en" datatype="x-memoq"><body><trans-unit id="u1" mq:segmentguid="g1"><source>Давление <ph id="1">&lt;UNIT&gt;</ph> 10 бар.</source><target>Pressure <ph id="1">&lt;UNIT&gt;</ph> 10 bar.</target></trans-unit><trans-unit id="u2" mq:segmentguid="g2"><source>Откройте клапан.</source><target>Open the valve.</target></trans-unit></body></file></xliff>',
        encoding="utf-8",
    )
    router = ModelRouter(
        {
            "bulk_translation": Route("bulk_translation", config.route_revision, provider),
            "hard_retry": Route("hard_retry", config.route_revision, provider),
        }
    )
    workflow = MQXLIFFProviderJobWorkflow(
        tmp_path / "runtime", router, BatchPlanner(BatchPlannerConfig(max_units=10))
    )
    job_id = workflow.create_job(workflow.register_source(source))
    assert workflow.render_and_validate_batched_job(job_id).state == "COMPLETED"
    assert len(workflow.store.usage(job_id)) == 1
    assert provider.last_latency_ms is not None
    workflow.close()
