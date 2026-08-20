# AI provider and routing specification

## Minimal contracts

Phase 4 implements this narrow translation surface with portable typed batch requests/responses, a `ModelRouter`, and deterministic `MockProvider` only. Strict response validation occurs before persistence; it rejects malformed/partial/duplicate/unknown result IDs and invalid protected tokens. No XML, file structure or database state crosses the provider boundary. See [Phase 4 evidence](PHASE4_MOCK_PROVIDER_ORCHESTRATION.md).

Phase 5 adds `ProxyAPIProvider` behind this exact interface, using only the OpenAI-compatible chat-completions JSON-schema path. URL/model/key are runtime configuration; HTTP/auth/error/usage details remain inside `providers/`. See [ProxyAPI evidence](PHASE5_PROXYAPI_PROVIDER.md).

Do not build a generalized AI orchestration framework. Translation workflows depend on one narrow common operation:

```text
TranslationProvider.capabilities() -> CapabilityDescriptor
TranslationProvider.translate(batch, route_config, idempotency_key?) -> TranslationResponse
```

The descriptor declares model IDs, supported languages (known/unknown/unsupported), context/output limits, native structured-output mode, streaming/batch/idempotency/status-lookup support, usage fields, rate-limit semantics and error taxonomy. Optional features are capability-specific interfaces rather than fake common methods: `ResearchProvider.research_with_sources`, `LinguisticQAProvider.evaluate`, and provider-specific batch/status operations behind their adapters. Workflows request a capability; they never branch on ProxyAPI or vendor name.

`ModelRouter` selects one of four named route configurations: `bulk_translation`, `hard_retry`, `terminology_research`, and optional `linguistic_qa`. A route names provider/model, prompt/schema revision, language/profile eligibility, limits, timeout, budget and a short fallback chain. No arbitrary capability graph is required.

## Structured translation schema

Requests contain batch/unit IDs, source text with controlled placeholders, required term constraints and bounded non-sensitive context. They contain no XML/OOXML, source-location tokens, UUIDs belonging to source files, formatting payload or file structure.

Phase 7 adds an optional portable `RequiredTerm` list containing only approved, matched term rules. Prompt revision `translation_prompt_v2_terminology` requires applicable terms and opaque protected-literal markers; it changes the execution fingerprint. TermBase resolution remains outside provider adapters.

Protected literal values are not provider contract data: segment text contains only opaque markers and restoration maps remain local to the workflow. A provider response is usable only after marker, inline, numeric/date and effective-term validation. Provider usage is recorded even when a structurally valid response is subsequently rejected by deterministic QA; pass-through units do not fabricate provider usage.

Responses contain exactly one result per requested unit: unit ID, target with placeholders, used term IDs, bounded flags/notes and usage when available. Model-reported `confidence` is optional diagnostic metadata only. Strict validation rejects duplicate/missing/unknown IDs, missing/unknown/duplicated/illegal placeholder topology, illegal fields and malformed structured output; there is no prose fallback. Native JSON schema is used when supported; otherwise the provider adapter may use constrained prompting plus the same strict validator, and the route declares the weaker capability.

## ProxyAPI boundary

ProxyAPI is the first external gateway adapter, not the domain interface. Its adapter maps heterogeneous upstream behavior into:

- capability discovery/config overrides for structured output, search, context and batch support;
- normalized transient rate-limit/timeout/transport errors versus terminal authentication, policy, unsupported-capability and invalid-response errors;
- upstream request/correlation IDs and `Retry-After` where available;
- input/output/cached/reasoning token usage without pretending unavailable fields are zero;
- price-table revision and actual or explicitly estimated cost;
- optional provider idempotency and execution-status lookup.

Useful gateway/search/batch features remain accessible through optional capability interfaces; the translation contract is not inflated to include them. A route is rejected before execution when required capabilities are absent.

## Audit, retry and security

Before each call persist execution fingerprint, route/prompt/schema revision, request digest, estimate and attempt state. After response persist result digest, upstream IDs, timing, usage/cost, error category and fallback chain. Logs/audit records are redacted by policy and contain neither secrets nor full client text. API keys live in Windows Credential Manager or an equivalent secure OS store; `.env` is development-only.

Provider idempotency is opportunistic. Local completed-fingerprint reuse prevents known duplicate calls, but a crash after the provider responds and before durable commit leaves an `unknown` attempt and may incur duplicate billing on retry. UI and audit report this rather than claiming exactly-once behavior. Research is invoked only for selected unknown/conflicting/high-salience terms or explicit user request and returns cited candidates, never approved knowledge.
