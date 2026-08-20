# Phase 5 — ProxyAPI provider adapter

## Endpoint and isolation

`ProxyAPIProvider` is isolated in `src/translink/providers/proxyapi.py` and implements the existing `TranslationProvider` contract. It uses one OpenAI-compatible path: `POST /chat/completions` under configurable `https://openai.api.proxyapi.ru/v1`. Chat completions was selected because its compatible `response_format` JSON-schema support maps directly to the existing one-batch/one-response contract; `/responses` is intentionally not implemented yet.

No workflow, adapter or persistence module knows URL/auth/header/HTTP response details. The provider receives only portable unit tokens and bounded context; it never receives MQXLIFF XML, source bytes or adapter state.

## Configuration and secrets

`ProxyAPIConfig.from_environment()` reads only runtime environment values: `PROXYAPI_API_KEY`, optional `PROXYAPI_BASE_URL`, and optional `PROXYAPI_MODEL`. Defaults are the official compatible base URL and `openai/gpt-5.6-luna`. `.env` is ignored; `.env.example` contains no secret. The adapter never logs/persists the key and normalizes failures without including credentials. Sampling is provider-route configuration: `temperature` defaults to `None` and is omitted entirely unless explicitly configured.

## Structured response and placeholders

The static prompt revision is `translation_prompt_v1`, included in the default route revision. The request uses JSON schema when configured and demands only `{results:[{unit_id,target,flags}]}`. The fallback accepts only raw JSON content; prose, markdown fences and malformed JSON are rejected. Placeholder text is represented as controlled `[[TL:<occurrence-id>]]` markers. Source display maps source occurrences to the exact target markers required by reconstruction. Unknown/unterminated markers and all response-schema violations fail before orchestration persistence; existing batch QA remains authoritative.

## Error and usage normalization

`401/403` become authentication failure; `429` rate-limit; timeout/connection/5xx become transient provider failures; other 4xx become non-retryable request errors; malformed response JSON becomes `InvalidProviderResponse`. The provider does not retry: the persisted workflow owns bounded retry/escalation. Prompt/completion token fields are normalized when supplied; cost remains unknown without a configured price revision. Response ID/model/latency are available as non-secret diagnostics. Real smoke evidence found that the configured model rejects `temperature`; default requests now omit it rather than using a model-name-specific workaround. HTTP 400 diagnostics retain only a bounded, redacted safe reason.

## Testing and network gate

All normal tests use injected offline HTTP transport. They cover success/usage, absent strict JSON, unknown placeholders, 401/429/500/400, environment configuration and key redaction. Network tests are marked `network` and `proxyapi`; they skip automatically without `PROXYAPI_API_KEY`.

The only network smoke is a single persisted two-unit synthetic MQXLIFF request, including a number/unit and protected placeholder. It never sends customer content. A private-content smoke is not implemented/run; it would require an explicit `ALLOW_PRIVATE_NETWORK_SMOKE=1` gate in a later task.

## Current smoke status

`PROXYAPI_API_KEY` was not present in this environment, so no network request was made and no customer data was transmitted. Offline implementation is ready for the controlled synthetic smoke.

## Next milestone

Before wider model use, run the explicitly configured synthetic smoke, then add evaluation/benchmark and review-quality evidence. Do not auto-run paid customer translation.
