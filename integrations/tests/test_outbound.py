from datetime import date, timedelta
from decimal import Decimal
import uuid
from unittest.mock import patch

from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.test import override_settings
from django.utils import timezone

from bookings.services import BookingLineInput, cancel_booking, create_booking
from core.models import Hotel
from integrations.adapters.fake import (
    FakeDistributionAdapter,
    get_fake_distribution_state,
    reset_fake_distribution_states,
)
from integrations.contracts import AdapterPushResult
from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    OutboundSyncJob,
)
from integrations.services.outbound import (
    enqueue_availability_reconciliation,
    process_outbound_job,
    recover_stale_outbound_jobs,
)
from rooms.models import Room, RoomCategory


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class OutboundAvailabilityTests(TestCase):
    check_in = date(2026, 10, 10)
    check_out = date(2026, 10, 12)

    def setUp(self):
        reset_fake_distribution_states()
        self.hotel = Hotel.objects.create(
            name='Hotel Outbound',
            address='Jakarta',
            phone='021',
            email='outbound@example.com',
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
        # Mapping activation deliberately creates an initial horizon sync.
        OutboundSyncJob.objects.all().delete()

    def create_local_booking(self):
        return create_booking(
            hotel=self.hotel,
            first_name='Budi',
            phone='08123',
            check_in_date=self.check_in,
            check_out_date=self.check_out,
            lines=(BookingLineInput(
                room_category=self.category,
                room=self.room,
                price_per_night=Decimal('300000'),
            ),),
            initial_status='CONFIRMED',
        )

    def test_booking_creation_enqueues_job_instead_of_calling_provider(self):
        self.create_local_booking()

        job = OutboundSyncJob.objects.get()
        self.assertEqual(job.connection, self.connection)
        self.assertEqual(job.room_category, self.category)
        self.assertEqual(job.date_from, self.check_in)
        self.assertEqual(job.date_to, self.check_out)
        self.assertEqual(job.status, OutboundSyncJob.Status.PENDING)
        self.assertEqual(
            get_fake_distribution_state(self.connection).received_availability,
            [],
        )

    def test_outbox_job_rolls_back_with_booking_transaction(self):
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.create_local_booking()
                raise RuntimeError('rollback')

        self.assertEqual(OutboundSyncJob.objects.count(), 0)
        self.assertEqual(self.hotel.bookings.count(), 0)

    def test_worker_sends_canonical_availability_and_marks_success(self):
        self.create_local_booking()
        job = OutboundSyncJob.objects.get()

        processed = process_outbound_job(job.id)

        self.assertEqual(processed.status, OutboundSyncJob.Status.SUCCEEDED)
        self.assertEqual(processed.attempt_count, 1)
        self.assertIsNotNone(processed.processed_at)
        self.assertEqual(processed.remote_request_id, 'fake-1')
        self.assertIsNone(processed.lease_token)
        self.connection.refresh_from_db()
        self.assertIsNotNone(self.connection.last_successful_sync_at)
        pushed_records, pushed_key = get_fake_distribution_state(
            self.connection
        ).received_availability[0]
        self.assertEqual(pushed_key, str(job.idempotency_key))
        self.assertEqual(
            [(record.date, record.available_units) for record in pushed_records],
            [(self.check_in, 0), (self.check_in + timedelta(days=1), 0)],
        )
        self.assertTrue(all(
            record.external_room_type_id == 'DELUXE-REMOTE'
            for record in pushed_records
        ))

    def test_worker_recomputes_desired_state_instead_of_sending_stale_snapshot(self):
        booking = self.create_local_booking()
        creation_job = OutboundSyncJob.objects.get()
        cancel_booking(
            hotel=self.hotel,
            booking_id=booking.id,
            actor=None,
            reason='Pembatalan pengujian outbox.',
        )

        process_outbound_job(creation_job.id)

        records, _ = get_fake_distribution_state(
            self.connection
        ).received_availability[0]
        self.assertEqual([record.available_units for record in records], [1, 1])
        self.assertEqual(OutboundSyncJob.objects.count(), 1)
        self.assertEqual(OutboundSyncJob.objects.get().id, creation_job.id)

    def test_retryable_failure_uses_same_idempotency_key_then_succeeds(self):
        self.create_local_booking()
        job = OutboundSyncJob.objects.get()
        state = get_fake_distribution_state(self.connection)
        state.push_failures_remaining = 1
        state.push_failure_retryable = True

        failed = process_outbound_job(job.id)

        self.assertEqual(failed.status, OutboundSyncJob.Status.FAILED)
        self.assertEqual(failed.attempt_count, 1)
        self.assertIsNotNone(failed.next_attempt_at)
        failed.next_attempt_at = timezone.now() - timedelta(seconds=1)
        failed.save(update_fields=['next_attempt_at'])

        succeeded = process_outbound_job(job.id)

        self.assertEqual(succeeded.status, OutboundSyncJob.Status.SUCCEEDED)
        self.assertEqual(succeeded.attempt_count, 2)
        self.assertEqual(
            state.received_availability[0][1],
            str(job.idempotency_key),
        )

    @override_settings(DISTRIBUTION_MAX_RETRY_ATTEMPTS=1)
    def test_retry_stops_after_configured_attempt_limit(self):
        self.create_local_booking()
        job = OutboundSyncJob.objects.get()
        state = get_fake_distribution_state(self.connection)
        state.push_failures_remaining = 1

        failed = process_outbound_job(job.id)

        self.assertEqual(failed.status, OutboundSyncJob.Status.FAILED)
        self.assertIsNone(failed.next_attempt_at)

    def test_stale_processing_job_is_recovered_for_retry(self):
        self.create_local_booking()
        job = OutboundSyncJob.objects.get()
        old_time = timezone.now() - timedelta(hours=1)
        OutboundSyncJob.objects.filter(id=job.id).update(
            status=OutboundSyncJob.Status.PROCESSING,
            lease_token=uuid.uuid4(),
            processing_started_at=old_time,
            last_attempt_at=old_time,
            updated_at=old_time,
        )

        recovered = recover_stale_outbound_jobs(stale_after=timedelta(minutes=15))

        job.refresh_from_db()
        self.assertEqual(recovered, 1)
        self.assertEqual(job.status, OutboundSyncJob.Status.FAILED)
        self.assertLessEqual(job.next_attempt_at, timezone.now())
        self.assertIn('berhenti', job.last_error)

    def test_late_worker_result_cannot_overwrite_recovered_job(self):
        self.create_local_booking()
        job = OutboundSyncJob.objects.get()

        def recover_during_provider_call(**kwargs):
            recovered = recover_stale_outbound_jobs(
                stale_after=timedelta(microseconds=1)
            )
            self.assertEqual(recovered, 1)
            return AdapterPushResult(
                success=True,
                remote_request_id='late-provider-result',
            )

        with patch.object(
            FakeDistributionAdapter,
            'push_availability',
            side_effect=recover_during_provider_call,
        ):
            processed = process_outbound_job(job.id)

        self.assertEqual(processed.status, OutboundSyncJob.Status.FAILED)
        self.assertEqual(processed.remote_request_id, '')
        self.assertIsNone(processed.lease_token)

    def test_room_sellable_status_change_enqueues_horizon_sync(self):
        self.room.operational_status = 'MAINTENANCE'
        with transaction.atomic():
            self.room.save(update_fields=['operational_status'])

        job = OutboundSyncJob.objects.get()
        self.assertEqual(job.date_from, timezone.localdate())
        self.assertEqual((job.date_to - job.date_from).days, 365)

    def test_one_booking_enqueues_each_active_provider_for_same_hotel(self):
        second_connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Fake Channel 2',
            external_property_id='HOTEL-1-B',
            is_active=True,
        )
        DistributionRoomTypeMapping.objects.create(
            connection=second_connection,
            room_category=self.category,
            external_room_type_id='ROOM-OTHER-PROVIDER',
        )
        OutboundSyncJob.objects.all().delete()

        self.create_local_booking()

        self.assertEqual(
            set(OutboundSyncJob.objects.values_list('connection_id', flat=True)),
            {self.connection.id, second_connection.id},
        )

    def test_reconciliation_can_target_only_one_connection(self):
        second_connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Fake Channel 2',
            external_property_id='HOTEL-1-B',
            is_active=True,
        )
        DistributionRoomTypeMapping.objects.create(
            connection=second_connection,
            room_category=self.category,
            external_room_type_id='ROOM-OTHER-PROVIDER',
        )
        OutboundSyncJob.objects.all().delete()

        result = enqueue_availability_reconciliation(connection=self.connection)

        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].connection, self.connection)
        self.assertFalse(
            OutboundSyncJob.objects.filter(connection=second_connection).exists()
        )

    def test_mapping_from_other_hotel_never_receives_job(self):
        other_hotel = Hotel.objects.create(
            name='Other Hotel',
            address='Bandung',
            phone='022',
            email='other@example.com',
        )
        other_category = RoomCategory.objects.create(
            hotel=other_hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
        )
        Room.objects.create(
            hotel=other_hotel,
            category=other_category,
            room_number='201',
        )
        other_connection = DistributionConnection.objects.create(
            hotel=other_hotel,
            provider_code='fake',
            display_name='Other Fake',
            external_property_id='OTHER-1',
            is_active=True,
        )
        DistributionRoomTypeMapping.objects.create(
            connection=other_connection,
            room_category=other_category,
            external_room_type_id='DELUXE-REMOTE',
        )
        OutboundSyncJob.objects.all().delete()

        self.create_local_booking()

        self.assertEqual(OutboundSyncJob.objects.count(), 1)
        self.assertEqual(OutboundSyncJob.objects.get().connection, self.connection)

    def test_inactive_connection_is_optional_and_creates_no_job(self):
        self.connection.is_active = False
        self.connection.save(update_fields=['is_active'])

        self.create_local_booking()

        self.assertEqual(OutboundSyncJob.objects.count(), 0)

    def test_reactivating_connection_enqueues_initial_horizon(self):
        self.connection.is_active = False
        self.connection.save(update_fields=['is_active'])
        OutboundSyncJob.objects.all().delete()

        self.connection.is_active = True
        self.connection.save(update_fields=['is_active'])

        job = OutboundSyncJob.objects.get()
        self.assertEqual(job.room_category, self.category)
        self.assertEqual((job.date_to - job.date_from).days, 365)

    def test_management_command_processes_pending_jobs(self):
        self.create_local_booking()

        call_command('process_outbound_sync', limit=1, verbosity=0)

        self.assertEqual(
            OutboundSyncJob.objects.get().status,
            OutboundSyncJob.Status.SUCCEEDED,
        )

    def test_reconciliation_management_command_enqueues_selected_connection(self):
        call_command(
            'reconcile_distribution_availability',
            connection_id=self.connection.id,
            verbosity=0,
        )

        job = OutboundSyncJob.objects.get()
        self.assertEqual(job.connection, self.connection)
        self.assertEqual((job.date_to - job.date_from).days, 365)
