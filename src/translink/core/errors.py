"""Typed errors at adapter and workflow boundaries."""


class TranslinkError(Exception):
    """Base class for expected Translink errors."""


class UnsupportedArtifactError(TranslinkError):
    """The input is not a supported artifact type."""


class MalformedArtifactError(TranslinkError):
    """The input cannot be parsed as a well-formed supported artifact."""


class IncompatibleArtifactError(TranslinkError):
    """The artifact is well formed but outside the implemented contract."""


class ExtractionError(TranslinkError):
    """A supported artifact could not be safely extracted."""


class InvalidPlaceholderStructureError(TranslinkError):
    """A target violates controlled placeholder invariants."""


class RenderError(TranslinkError):
    """A derived artifact could not be rendered safely."""


class RoundTripValidationError(TranslinkError):
    """A rendered artifact violates required round-trip invariants."""


class DatabaseError(TranslinkError):
    """The local execution database could not be opened or used safely."""


class ArtifactStorageError(TranslinkError):
    """An immutable artifact could not be stored or read safely."""


class ArtifactHashMismatch(ArtifactStorageError):
    """Artifact bytes do not match their registered SHA-256."""


class InvalidStateTransition(TranslinkError):
    """A workflow attempted an invalid durable state transition."""


class JobNotFound(TranslinkError):
    """The requested local job does not exist."""


class CheckpointError(TranslinkError):
    """A job checkpoint is incomplete or inconsistent."""


class InjectedCrash(TranslinkError):
    """A deterministic test-only interruption at a crash boundary."""


class ProviderUnavailable(TranslinkError):
    """A provider route is temporarily unavailable."""


class ProviderTimeout(ProviderUnavailable):
    """A provider did not finish within its configured timeout."""


class InvalidProviderResponse(TranslinkError):
    """A provider response violates the structured translation contract."""


class RouteExhausted(TranslinkError):
    """No configured retry/escalation route remains for a batch."""


class ProviderAuthenticationError(TranslinkError):
    """Provider credentials were rejected."""


class ProviderRateLimited(ProviderUnavailable):
    """Provider refused work temporarily due to a rate limit."""


class ProviderRequestError(TranslinkError):
    """The local request is invalid for the selected provider/model."""


class TerminologyConflictError(TranslinkError):
    """Effective approved terminology conflicts and cannot be guessed safely."""
