from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from bookings.models import Booking
from bookings.services import BookingLineInput, create_booking
from core.models import Hotel
from integrations.adapters.fake import (
    FakeAuthenticationError,
    FakeDistributionAdapter,
    FakeDistributionState,
    encode_fake_event,
)
from integrations.contracts import (
    NormalizedAvailability,
    NormalizedGuest,
    NormalizedReservationEvent,
    NormalizedReservationItem,
    ReservationEventType,
)
from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    ExternalReservation,
    InboundEvent,
    OutboundSyncJob,
)
from integrations.services.inbound import (
    IdempotencyConflictError,
    ingest_inbound_payload,
    process_inbound_event,
)
from rooms.models import Room, RoomCategory
from rooms.services.availability import get_category_availability


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class InboundReservationTests(TestCase):
    headers = {'X-Fake-Signature': 'fake-signature'}

    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Integration',
            address='Jakarta',
            phone='021',
            email='integration@example.com',
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
        )
        self.room = Room.objects.create(
            hotel=self.hotel,
            category=self.category,
            room_number='101',
        )
        self.connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Fake Channel',
            external_property_id='HOTEL-1',
            is_active=True,
        )
        self.mapping = DistributionRoomTypeMapping.objects.create(
            connection=self.connection,
            room_category=self.category,
            external_room_type_id='DELUXE-REMOTE',
        )
        OutboundSyncJob.objects.all().delete()

    def make_event(
        self,
        *,
        event_key='event-1',
        reservation_id='reservation-1',
        event_type=ReservationEventType.CREATED,
        revision='1',
        occurred_at=datetime(2026, 10, 1, 10, tzinfo=UTC),
        check_in=date(2026, 10, 10),
        check_out=date(2026, 10, 12),
        room_type_id='DELUXE-REMOTE',
        price=Decimal('300000'),
        total=Decimal('600000'),
    ):
        snapshot_required = event_type != ReservationEventType.CANCELED
        return NormalizedReservationEvent(
            idempotency_key=event_key,
            external_event_id=f'remote-{event_key}',
            external_reservation_id=reservation_id,
            event_type=event_type,
            remote_status=event_type.value,
            remote_revision=revision,
            occurred_at=occurred_at,
            check_in_date=check_in if snapshot_required else None,
            check_out_date=check_out if snapshot_required else None,
            guest=(
                NormalizedGuest(
                    first_name='Budi',
                    last_name='Santoso',
                    email='budi@example.com',
                )
                if snapshot_required else None
            ),
            items=(
                NormalizedReservationItem(
                    external_item_id='item-1',
                    external_room_type_id=room_type_id,
                    external_rate_plan_id='BAR',
                    price_per_night=price,
                    guest_name='Budi Santoso',
                ),
            ) if snapshot_required else (),
            total_amount=total if snapshot_required else None,
            upstream_channel='Example OTA',
        )

    def ingest_and_process(self, event):
        result = ingest_inbound_payload(
            connection=self.connection,
            payload=encode_fake_event(event),
            headers=self.headers,
        )
        return result, process_inbound_event(result.event.id)

    def test_new_reservation_creates_local_booking_and_reduces_availability(self):
        result, processed = self.ingest_and_process(self.make_event())

        self.assertTrue(result.created)
        self.assertEqual(processed.status, InboundEvent.Status.PROCESSED)
        external = ExternalReservation.objects.select_related('booking__guest').get()
        self.assertEqual(external.booking.status, 'CONFIRMED')
        self.assertEqual(external.booking.source, 'Fake Channel')
        self.assertEqual(external.booking.external_id, 'reservation-1')
        self.assertEqual(external.booking.guest.first_name, 'Budi')
        self.assertEqual(external.booking.guest.phone, '')
        self.assertEqual(external.remote_revision, '1')
        self.assertEqual(external.upstream_channel, 'Example OTA')
        self.assertIsNone(external.items.get().booking_item.room_id)
        self.assertEqual(OutboundSyncJob.objects.count(), 1)
        availability = get_category_availability(
            hotel=self.hotel,
            room_category=self.category,
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
        )
        self.assertEqual([day.available_units for day in availability], [0, 0])

    def test_same_delivery_is_idempotent(self):
        event = self.make_event()
        first = ingest_inbound_payload(
            connection=self.connection,
            payload=encode_fake_event(event),
            headers=self.headers,
        )
        process_inbound_event(first.event.id)
        second = ingest_inbound_payload(
            connection=self.connection,
            payload=encode_fake_event(event),
            headers=self.headers,
        )
        processed_again = process_inbound_event(second.event.id)

        self.assertFalse(second.created)
        self.assertEqual(second.event.id, first.event.id)
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(ExternalReservation.objects.count(), 1)
        self.assertEqual(processed_again.attempt_count, 1)

    def test_same_idempotency_key_with_different_payload_is_rejected(self):
        first = self.make_event()
        changed = self.make_event(price=Decimal('310000'), total=Decimal('620000'))
        ingest_inbound_payload(
            connection=self.connection,
            payload=encode_fake_event(first),
            headers=self.headers,
        )

        with self.assertRaises(IdempotencyConflictError):
            ingest_inbound_payload(
                connection=self.connection,
                payload=encode_fake_event(changed),
                headers=self.headers,
            )

    def test_newer_modification_replaces_snapshot_without_new_booking(self):
        self.ingest_and_process(self.make_event())
        original = ExternalReservation.objects.get()
        modified = self.make_event(
            event_key='event-2',
            event_type=ReservationEventType.MODIFIED,
            revision='2',
            occurred_at=datetime(2026, 10, 2, 10, tzinfo=UTC),
            check_out=date(2026, 10, 13),
            price=Decimal('325000'),
            total=Decimal('975000'),
        )

        _, processed = self.ingest_and_process(modified)

        original.refresh_from_db()
        original.booking.refresh_from_db()
        self.assertEqual(processed.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(original.booking.check_out_date, date(2026, 10, 13))
        self.assertEqual(original.booking.total_amount, Decimal('975000'))
        self.assertEqual(original.remote_revision, '2')
        self.assertEqual(original.items.get().booking_item.price_per_night, Decimal('325000'))

    def test_cancellation_preserves_history_and_releases_availability(self):
        self.ingest_and_process(self.make_event())
        canceled = self.make_event(
            event_key='event-2',
            event_type=ReservationEventType.CANCELED,
            revision='2',
            occurred_at=datetime(2026, 10, 2, 10, tzinfo=UTC),
        )

        _, processed = self.ingest_and_process(canceled)

        external = ExternalReservation.objects.select_related('booking').get()
        self.assertEqual(processed.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(external.booking.status, 'CANCELED')
        self.assertEqual(external.booking.items.count(), 1)
        availability = get_category_availability(
            hotel=self.hotel,
            room_category=self.category,
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
        )
        self.assertEqual([day.available_units for day in availability], [1, 1])

    def test_cancellation_after_check_in_is_blocked_for_manual_attention(self):
        self.ingest_and_process(self.make_event())
        external = ExternalReservation.objects.select_related('booking').get()
        external.booking.status = 'CHECKED_IN'
        external.booking.save(update_fields=['status'])
        canceled = self.make_event(
            event_key='event-2',
            event_type=ReservationEventType.CANCELED,
            revision='2',
            occurred_at=datetime(2026, 10, 2, 10, tzinfo=UTC),
        )

        _, processed = self.ingest_and_process(canceled)

        external.refresh_from_db()
        external.booking.refresh_from_db()
        self.assertEqual(processed.status, InboundEvent.Status.BLOCKED)
        self.assertEqual(external.booking.status, 'CHECKED_IN')
        self.assertEqual(
            external.sync_state,
            ExternalReservation.SyncState.REQUIRES_ATTENTION,
        )

    def test_unmapped_room_type_is_blocked_without_partial_booking(self):
        result, processed = self.ingest_and_process(
            self.make_event(room_type_id='UNKNOWN')
        )

        result.event.refresh_from_db()
        self.assertEqual(processed.status, InboundEvent.Status.BLOCKED)
        self.assertEqual(result.event.attempt_count, 1)
        self.assertIn('UNKNOWN', processed.last_error)
        self.assertEqual(Booking.objects.count(), 0)

    def test_operator_can_retry_blocked_event_after_mapping_is_fixed(self):
        result, blocked = self.ingest_and_process(
            self.make_event(room_type_id='UNKNOWN')
        )
        mapped_category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Suite',
            base_price=Decimal('500000'),
        )
        Room.objects.create(
            hotel=self.hotel,
            category=mapped_category,
            room_number='201',
        )
        DistributionRoomTypeMapping.objects.create(
            connection=self.connection,
            room_category=mapped_category,
            external_room_type_id='UNKNOWN',
        )

        call_command(
            'process_inbound_events',
            limit=10,
            include_blocked=True,
            verbosity=0,
        )

        result.event.refresh_from_db()
        self.assertEqual(blocked.status, InboundEvent.Status.BLOCKED)
        self.assertEqual(result.event.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(result.event.attempt_count, 2)
        self.assertEqual(
            ExternalReservation.objects.get().booking.items.get().room_category,
            mapped_category,
        )

    def test_transient_processor_failure_is_scheduled_for_retry(self):
        result = ingest_inbound_payload(
            connection=self.connection,
            payload=encode_fake_event(self.make_event()),
            headers=self.headers,
        )
        with patch(
            'integrations.services.inbound._create_external_reservation',
            side_effect=RuntimeError('temporary database dependency'),
        ):
            failed = process_inbound_event(result.event.id)

        self.assertEqual(failed.status, InboundEvent.Status.FAILED)
        self.assertEqual(failed.attempt_count, 1)
        self.assertIsNotNone(failed.next_attempt_at)
        not_due = process_inbound_event(result.event.id)
        self.assertEqual(not_due.attempt_count, 1)

        failed.next_attempt_at = timezone.now() - timedelta(seconds=1)
        failed.save(update_fields=['next_attempt_at'])
        call_command('process_inbound_events', limit=10, verbosity=0)

        result.event.refresh_from_db()
        self.assertEqual(result.event.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(result.event.attempt_count, 2)

    def test_room_mapping_from_another_hotel_is_never_used(self):
        self.mapping.is_active = False
        self.mapping.save(update_fields=['is_active'])
        other_hotel = Hotel.objects.create(
            name='Hotel Other',
            address='Bandung',
            phone='022',
            email='other@example.com',
        )
        other_category = RoomCategory.objects.create(
            hotel=other_hotel,
            name='Deluxe Other',
            base_price=Decimal('300000'),
        )
        other_connection = DistributionConnection.objects.create(
            hotel=other_hotel,
            provider_code='fake',
            display_name='Fake Other',
            external_property_id='HOTEL-2',
            is_active=True,
        )
        DistributionRoomTypeMapping.objects.create(
            connection=other_connection,
            room_category=other_category,
            external_room_type_id='DELUXE-REMOTE',
        )

        _, processed = self.ingest_and_process(self.make_event())

        self.assertEqual(processed.status, InboundEvent.Status.BLOCKED)
        self.assertEqual(Booking.objects.filter(hotel=self.hotel).count(), 0)
        self.assertEqual(Booking.objects.filter(hotel=other_hotel).count(), 0)

    def test_inbound_reservation_is_recorded_even_when_inventory_is_oversold(self):
        create_booking(
            hotel=self.hotel,
            first_name='Walk In',
            phone='08123',
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
            lines=(BookingLineInput(
                room_category=self.category,
                room=self.room,
                price_per_night=Decimal('300000'),
            ),),
            initial_status='CONFIRMED',
        )

        _, processed = self.ingest_and_process(self.make_event())

        external = ExternalReservation.objects.get()
        self.assertEqual(processed.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(
            external.sync_state,
            ExternalReservation.SyncState.REQUIRES_ATTENTION,
        )
        availability = get_category_availability(
            hotel=self.hotel,
            room_category=self.category,
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
        )
        self.assertEqual([day.oversold_units for day in availability], [1, 1])

    def test_older_out_of_order_event_is_ignored(self):
        current = self.make_event(
            revision='2',
            occurred_at=datetime(2026, 10, 2, 10, tzinfo=UTC),
        )
        self.ingest_and_process(current)
        older = self.make_event(
            event_key='event-old',
            event_type=ReservationEventType.MODIFIED,
            revision='1',
            occurred_at=datetime(2026, 10, 1, 10, tzinfo=UTC),
            check_out=date(2026, 10, 15),
            total=Decimal('1500000'),
        )

        _, processed = self.ingest_and_process(older)

        external = ExternalReservation.objects.select_related('booking').get()
        self.assertEqual(processed.status, InboundEvent.Status.IGNORED)
        self.assertEqual(external.booking.check_out_date, date(2026, 10, 12))
        self.assertEqual(external.remote_revision, '2')

    def test_cancellation_tombstone_prevents_late_create(self):
        cancellation = self.make_event(
            event_key='cancel-first',
            event_type=ReservationEventType.CANCELED,
            revision='2',
            occurred_at=datetime(2026, 10, 2, 10, tzinfo=UTC),
        )
        _, canceled = self.ingest_and_process(cancellation)
        late_create = self.make_event(
            event_key='late-create',
            revision='1',
            occurred_at=datetime(2026, 10, 1, 10, tzinfo=UTC),
        )

        _, processed = self.ingest_and_process(late_create)

        self.assertEqual(canceled.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(processed.status, InboundEvent.Status.IGNORED)
        self.assertEqual(Booking.objects.count(), 0)

    def test_modification_before_create_requires_reconciliation(self):
        modified = self.make_event(event_type=ReservationEventType.MODIFIED)

        _, processed = self.ingest_and_process(modified)

        self.assertEqual(processed.status, InboundEvent.Status.BLOCKED)
        self.assertIn('reconciliation', processed.last_error)
        self.assertEqual(Booking.objects.count(), 0)

    def test_bad_signature_is_rejected_before_event_is_stored(self):
        with self.assertRaises(FakeAuthenticationError):
            ingest_inbound_payload(
                connection=self.connection,
                payload=encode_fake_event(self.make_event()),
                headers={'X-Fake-Signature': 'wrong'},
            )

        self.assertEqual(InboundEvent.objects.count(), 0)

    def test_amount_mismatch_is_flagged_for_attention(self):
        _, processed = self.ingest_and_process(
            self.make_event(total=Decimal('1'))
        )

        self.assertEqual(processed.status, InboundEvent.Status.PROCESSED)
        self.assertEqual(
            ExternalReservation.objects.get().sync_state,
            ExternalReservation.SyncState.REQUIRES_ATTENTION,
        )


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class FakeAdapterTests(TestCase):
    def test_availability_push_can_fail_then_succeed_deterministically(self):
        state = FakeDistributionState()
        adapter = FakeDistributionAdapter(state=state)
        records = (
            NormalizedAvailability(
                external_room_type_id='DELUXE-REMOTE',
                date=date(2026, 10, 10),
                available_units=2,
            ),
        )
        adapter.fail_next_pushes(count=1, retryable=True)

        failed = adapter.push_availability(records=records, idempotency_key='job-1')
        succeeded = adapter.push_availability(records=records, idempotency_key='job-1')

        self.assertFalse(failed.success)
        self.assertTrue(failed.retryable)
        self.assertTrue(succeeded.success)
        self.assertEqual(state.received_availability, [(records, 'job-1')])
