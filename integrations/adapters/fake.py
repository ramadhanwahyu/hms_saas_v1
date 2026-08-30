from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
import json

from integrations.adapters.base import (
    AdapterDefinition,
    AdapterNotFoundError,
    InboundAuthenticationError,
    InboundPayloadError,
)
from integrations.adapters.registry import adapter_registry
from integrations.contracts import (
    AdapterCapability,
    AdapterPushResult,
    NormalizedAvailability,
    NormalizedGuest,
    NormalizedReservationEvent,
    NormalizedReservationItem,
    ReservationEventType,
)


class FakeAuthenticationError(InboundAuthenticationError):
    pass


class FakePayloadError(InboundPayloadError):
    pass


@dataclass
class FakeDistributionState:
    queued_payloads: list[bytes] = field(default_factory=list)
    received_availability: list[tuple[tuple[NormalizedAvailability, ...], str]] = field(
        default_factory=list
    )
    push_failures_remaining: int = 0
    push_failure_retryable: bool = True


_connection_states = {}


def get_fake_distribution_state(connection):
    if connection is None or connection.pk is None:
        return FakeDistributionState()
    return _connection_states.setdefault(connection.pk, FakeDistributionState())


def reset_fake_distribution_states():
    _connection_states.clear()


class FakeDistributionAdapter:
    """Deterministic adapter used to exercise integration workflows without I/O."""

    signature = 'fake-signature'

    def __init__(self, connection=None, state=None):
        self.connection = connection
        self.state = state or get_fake_distribution_state(connection)

    def verify_request(self, *, payload, headers):
        normalized_headers = {key.lower(): value for key, value in headers.items()}
        if normalized_headers.get('x-fake-signature') != self.signature:
            raise FakeAuthenticationError('Fake signature tidak valid.')
        try:
            decoded = json.loads(payload.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FakePayloadError('Payload fake harus berupa JSON UTF-8 yang valid.') from exc
        if not isinstance(decoded, dict):
            raise FakePayloadError('Payload fake harus berupa object JSON.')

    def normalize_event(self, *, payload, headers):
        self.verify_request(payload=payload, headers=headers)
        data = json.loads(payload.decode('utf-8'))
        try:
            event_type = ReservationEventType(data['event_type'])
            guest_data = data.get('guest')
            guest = NormalizedGuest(
                first_name=guest_data.get('first_name', ''),
                last_name=guest_data.get('last_name', ''),
                phone=guest_data.get('phone', ''),
                email=guest_data.get('email', ''),
            ) if guest_data else None
            items = tuple(
                NormalizedReservationItem(
                    external_item_id=item['external_item_id'],
                    external_room_type_id=item['external_room_type_id'],
                    external_rate_plan_id=item.get('external_rate_plan_id', ''),
                    price_per_night=Decimal(str(item['price_per_night'])),
                    guest_name=item.get('guest_name', ''),
                )
                for item in data.get('items', [])
            )
            return NormalizedReservationEvent(
                idempotency_key=data['idempotency_key'],
                external_event_id=data.get('external_event_id', ''),
                external_reservation_id=data['external_reservation_id'],
                event_type=event_type,
                remote_status=data.get('remote_status', ''),
                remote_revision=str(data.get('remote_revision', '')),
                occurred_at=(
                    datetime.fromisoformat(data['occurred_at'])
                    if data.get('occurred_at') else None
                ),
                check_in_date=(
                    date.fromisoformat(data['check_in_date'])
                    if data.get('check_in_date') else None
                ),
                check_out_date=(
                    date.fromisoformat(data['check_out_date'])
                    if data.get('check_out_date') else None
                ),
                guest=guest,
                items=items,
                total_amount=(
                    Decimal(str(data['total_amount']))
                    if data.get('total_amount') is not None else None
                ),
                currency=data.get('currency', 'IDR'),
                upstream_channel=data.get('upstream_channel', ''),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise FakePayloadError(f'Payload fake tidak valid: {exc}') from exc

    def queue_payload(self, payload):
        self.state.queued_payloads.append(payload)

    def pull_payloads(self):
        payloads = tuple(self.state.queued_payloads)
        self.state.queued_payloads.clear()
        return payloads

    def fail_next_pushes(self, count=1, retryable=True):
        self.state.push_failures_remaining = count
        self.state.push_failure_retryable = retryable

    def push_availability(self, *, records, idempotency_key):
        if self.state.push_failures_remaining:
            self.state.push_failures_remaining -= 1
            return AdapterPushResult(
                success=False,
                retryable=self.state.push_failure_retryable,
                message='Simulated fake provider failure.',
            )
        normalized_records = tuple(records)
        self.state.received_availability.append((normalized_records, idempotency_key))
        return AdapterPushResult(
            success=True,
            remote_request_id=f'fake-{len(self.state.received_availability)}',
        )


def encode_fake_event(event):
    from integrations.serialization import reservation_event_to_payload

    return json.dumps(reservation_event_to_payload(event)).encode('utf-8')


def register_fake_adapter():
    try:
        return adapter_registry.get('fake')
    except AdapterNotFoundError:
        return adapter_registry.register(AdapterDefinition(
            code='fake',
            display_name='Fake Distribution Provider',
            factory=FakeDistributionAdapter,
            capabilities=frozenset({
                AdapterCapability.INBOUND_WEBHOOK,
                AdapterCapability.INBOUND_POLLING,
                AdapterCapability.OUTBOUND_AVAILABILITY,
            }),
        ))
