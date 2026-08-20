"""Provider-neutral structured translation contract and deterministic test provider."""

from .contract import (
    BatchUsage,
    ModelRouter,
    ProviderCapabilities,
    RequiredTerm,
    Route,
    SegmentRequest,
    SegmentResponse,
    TranslationBatchRequest,
    TranslationBatchResponse,
    TranslationProvider,
)
from .mock import MockProvider, MockProviderMode
from .proxyapi import ProxyAPIConfig, ProxyAPIProvider

__all__ = [
    "BatchUsage",
    "ModelRouter",
    "MockProvider",
    "MockProviderMode",
    "ProviderCapabilities",
    "RequiredTerm",
    "SegmentRequest",
    "SegmentResponse",
    "TranslationBatchRequest",
    "TranslationBatchResponse",
    "TranslationProvider",
    "ProxyAPIConfig",
    "ProxyAPIProvider",
    "Route",
]
