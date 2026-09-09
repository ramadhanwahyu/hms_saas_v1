from datetime import date
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase, override_settings

from core.models import Hotel
from integrations.adapters.fake import encode_fake_event, reset_fake_distribution_states
from integrations.contracts import (
    NormalizedGuest,
    NormalizedReservationEvent,
    NormalizedReservationItem,
    ReservationEventType,
)
from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    InboundEvent,
    OutboundSyncJob,
)
from integrations.services.inbound import ingest_inbound_payload
from integrations.services.worker import (
    DistributionWorkerError,
    run_distribution_worker_cycle,
)
from integrations.services.health import get_distribution_health
from rooms.models import Room, RoomCategory


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class DistributionWorkerTests(TestCase):
    def setUp(self):
        reset_fake_distribution_states()
        self.hotel = Hotel.objects.create(
            name='Hotel Worker',
            address='Jakarta',
            phone='021',
            email='worker@example.com',
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
        )
        Room.objects.create(hotel=self.hotel, category=self.category, room_number='101')
        self.connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Fake Worker',
            external_property_id='WORKER-HOTEL',
            is_active=True,
        )
        DistributionRoomTypeMapping.objects.create(
            connection=self.connection,
            room_category=self.category,
            external_room_type_id='DELUXE-REMOTE',
        )

    def queue_reservation(self, *, event_key='worker-event-1'):
        event = NormalizedReservationEvent(
            idempotency_key=event_key,
            external_event_id=f'remote-{event_key}',
            external_reservation_id='WORKER-RESERVATION-1',
            event_type=ReservationEventType.CREATED,
            remote_status='CONFIRMED',
            remote_revision='1',
            occurred_at=None,
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
            guest=NormalizedGuest(first_name='Worker Guest'),
            items=(NormalizedReservationItem(
                external_item_id='WORKER-ITEM-1',
                external_room_type_id='DELUXE-REMOTE',
                price_per_night=Decimal('300000'),
                guest_name='Worker Guest',
            ),),
            total_amount=Decimal('600000'),
            upstream_channel='Fake Worker',
        )
        return ingest_inbound_payload(
            connection=self.connection,
            payload=encode_fake_event(event),
            headers={'X-Fake-Signature': 'fake-signature'},
        ).event

    def test_cycle_processes_inbound_then_its_outbound_availability_job(self):
        event = self.queue_reservation()

        result = run_distribution_worker_cycle(inbound_limit=10, outbound_limit=10)

        event.refresh_from_db()
        job = OutboundSyncJob.objects.get(connection=self.connection)
        self.assertEqual(result.inbound_count, 1)
        self.assertEqual(result.outbound_count, 1)
        self.assertEqual(event.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(self.hotel.bookings.count(), 1)
        self.assertEqual(job.status, OutboundSyncJob.Status.SUCCEEDED)
        self.assertTrue(get_distribution_health().worker_healthy)

    def test_once_command_processes_pending_event_without_sleeping(self):
        event = self.queue_reservation()

        call_command('run_distribution_worker', '--once', verbosity=0)

        event.refresh_from_db()
        self.assertEqual(event.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(self.hotel.bookings.count(), 1)

    def test_cycle_requires_positive_batch_limits(self):
        with self.assertRaises(DistributionWorkerError):
            run_distribution_worker_cycle(inbound_limit=0, outbound_limit=1)
