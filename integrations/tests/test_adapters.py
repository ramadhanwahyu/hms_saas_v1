from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from integrations.adapters.base import (
    AdapterDefinition,
    AdapterNotFoundError,
    DuplicateAdapterError,
)
from integrations.adapters.registry import AdapterRegistry
from integrations.contracts import (
    AdapterCapability,
    NormalizedAvailability,
    NormalizedReservationEvent,
    ReservationEventType,
)


class DummyAdapter:
    def __init__(self, marker=None):
        self.marker = marker


class AdapterRegistryTests(SimpleTestCase):
    def test_registry_normalizes_code_and_builds_adapter(self):
        registry = AdapterRegistry()
        definition = registry.register(AdapterDefinition(
            code='Fake-Channel',
            display_name='Fake Channel',
            factory=DummyAdapter,
            capabilities=frozenset({AdapterCapability.OUTBOUND_AVAILABILITY}),
        ))

        adapter = registry.create('FAKE-CHANNEL', marker='ok')

        self.assertEqual(definition.code, 'fake-channel')
        self.assertEqual(adapter.marker, 'ok')
        self.assertIn(
            AdapterCapability.OUTBOUND_AVAILABILITY,
            registry.get('fake-channel').capabilities,
        )

    def test_registry_rejects_duplicate_adapter(self):
        registry = AdapterRegistry()
        registry.register(AdapterDefinition('fake', 'Fake', DummyAdapter))

        with self.assertRaises(DuplicateAdapterError):
            registry.register(AdapterDefinition('FAKE', 'Another Fake', DummyAdapter))

    def test_registry_reports_missing_adapter(self):
        with self.assertRaises(AdapterNotFoundError):
            AdapterRegistry().get('missing')


class NormalizedContractTests(SimpleTestCase):
    def test_reservation_contract_rejects_invalid_stay(self):
        with self.assertRaises(ValueError):
            NormalizedReservationEvent(
                idempotency_key='event-1',
                external_reservation_id='reservation-1',
                event_type=ReservationEventType.CREATED,
                remote_status='confirmed',
                check_in_date=date(2026, 10, 12),
                check_out_date=date(2026, 10, 10),
            )

    def test_availability_contract_rejects_negative_units(self):
        with self.assertRaises(ValueError):
            NormalizedAvailability(
                external_room_type_id='room-type-1',
                date=date(2026, 10, 10),
                available_units=-1,
            )

    def test_normalized_contract_keeps_decimal_amount(self):
        event = NormalizedReservationEvent(
            idempotency_key='event-1',
            external_reservation_id='reservation-1',
            event_type=ReservationEventType.CREATED,
            remote_status='confirmed',
            total_amount=Decimal('450000.00'),
        )

        self.assertEqual(event.total_amount, Decimal('450000.00'))
