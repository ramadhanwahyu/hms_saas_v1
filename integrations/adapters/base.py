from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from integrations.contracts import (
    AdapterCapability,
    AdapterPushResult,
    NormalizedAvailability,
    NormalizedReservationEvent,
)


class AdapterNotFoundError(LookupError):
    pass


class DuplicateAdapterError(ValueError):
    pass


class InboundAuthenticationError(ValueError):
    """The provider request could not be authenticated."""


class InboundPayloadError(ValueError):
    """The provider request is syntactically or semantically invalid."""


@dataclass(frozen=True)
class AdapterDefinition:
    code: str
    display_name: str
    factory: Callable[..., Any]
    capabilities: frozenset[AdapterCapability] = frozenset()

    def __post_init__(self):
        normalized_code = self.code.strip().lower()
        if not normalized_code:
            raise ValueError('Adapter code wajib diisi.')
        object.__setattr__(self, 'code', normalized_code)


@runtime_checkable
class ReservationIngressAdapter(Protocol):
    def verify_request(self, *, payload: bytes, headers: Mapping[str, str]) -> None:
        """Raise an adapter-specific error when the inbound request is invalid."""

    def normalize_event(
        self,
        *,
        payload: bytes,
        headers: Mapping[str, str],
    ) -> NormalizedReservationEvent:
        """Translate provider payload into the provider-agnostic reservation contract."""


@runtime_checkable
class AvailabilityPushAdapter(Protocol):
    def push_availability(
        self,
        *,
        records: tuple[NormalizedAvailability, ...],
        idempotency_key: str,
    ) -> AdapterPushResult:
        """Send normalized desired-state availability to the provider."""
