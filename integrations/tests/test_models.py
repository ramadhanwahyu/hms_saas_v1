from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings

from bookings.models import Booking, BookingItem, Guest
from core.models import Hotel
from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    ExternalReservation,
    ExternalReservationItem,
    InboundEvent,
    IntegrationAuditLog,
    OutboundSyncJob,
)
from rooms.models import Room, RoomCategory


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class IntegrationModelTests(TestCase):
    def setUp(self):
        self.hotel_a = Hotel.objects.create(
            name='Hotel A', address='Jakarta', phone='1', email='a@example.com'
        )
        self.hotel_b = Hotel.objects.create(
            name='Hotel B', address='Bandung', phone='2', email='b@example.com'
        )
        self.category_a = RoomCategory.objects.create(
            hotel=self.hotel_a,
            name='Deluxe A',
            base_price=Decimal('300000'),
        )
        self.category_b = RoomCategory.objects.create(
            hotel=self.hotel_b,
            name='Deluxe B',
            base_price=Decimal('300000'),
        )
        self.room_a = Room.objects.create(
            hotel=self.hotel_a, category=self.category_a, room_number='101'
        )
        self.room_b = Room.objects.create(
            hotel=self.hotel_b, category=self.category_b, room_number='101'
        )
        self.booking_a, self.booking_item_a = self.create_booking(
            hotel=self.hotel_a,
            category=self.category_a,
            room=self.room_a,
            reference='BOOKING-A',
        )
        self.booking_b, self.booking_item_b = self.create_booking(
            hotel=self.hotel_b,
            category=self.category_b,
            room=self.room_b,
            reference='BOOKING-B',
        )
        self.connection_a = DistributionConnection.objects.create(
            hotel=self.hotel_a,
            provider_code='Fake-Channel',
            display_name='Fake Channel A',
            external_property_id='property-1',
        )
        self.connection_b = DistributionConnection.objects.create(
            hotel=self.hotel_b,
            provider_code='fake-channel',
            display_name='Fake Channel B',
            external_property_id='property-1',
        )

    def create_booking(self, *, hotel, category, room, reference):
        guest = Guest.objects.create(
            hotel=hotel, first_name=reference, phone=f'08{reference}'
        )
        booking = Booking.objects.create(
            hotel=hotel,
            guest=guest,
            booking_reference=reference,
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
            status='CONFIRMED',
        )
        item = BookingItem.objects.create(
            booking=booking,
            room_category=category,
            room=room,
            price_per_night=Decimal('300000'),
        )
        return booking, item

    def test_connection_is_property_mapping_and_is_scoped_per_hotel(self):
        self.assertEqual(self.connection_a.provider_code, 'fake-channel')
        self.assertEqual(self.connection_a.external_property_id, 'property-1')
        self.assertNotEqual(self.connection_a.hotel_id, self.connection_b.hotel_id)

        with self.assertRaises(ValidationError):
            DistributionConnection.objects.create(
                hotel=self.hotel_a,
                provider_code='fake-channel',
                display_name='Duplicate',
                external_property_id='property-1',
            )

    def test_connection_identity_is_locked_after_sync_history_exists(self):
        OutboundSyncJob.objects.create(
            connection=self.connection_a,
            room_category=self.category_a,
            date_from=date(2026, 10, 10),
            date_to=date(2026, 10, 12),
        )
        self.connection_a.external_property_id = 'changed-property'

        with self.assertRaises(ValidationError):
            self.connection_a.save()

    def test_webhook_public_identifier_is_immutable(self):
        original = self.connection_a.webhook_public_id
        self.connection_a.webhook_public_id = '00000000-0000-0000-0000-000000000001'

        with self.assertRaises(ValidationError):
            self.connection_a.save()

        self.connection_a.refresh_from_db()
        self.assertEqual(self.connection_a.webhook_public_id, original)

    def test_inactive_hotel_cannot_enable_connection(self):
        self.hotel_a.is_active = False
        self.hotel_a.save(update_fields=['is_active'])

        with self.assertRaises(ValidationError):
            DistributionConnection.objects.create(
                hotel=self.hotel_a,
                provider_code='another-channel',
                display_name='Active connection',
                external_property_id='property-2',
                is_active=True,
            )

    def test_room_mapping_rejects_cross_tenant_category(self):
        with self.assertRaises(ValidationError):
            DistributionRoomTypeMapping.objects.create(
                connection=self.connection_a,
                room_category=self.category_b,
                external_room_type_id='remote-deluxe',
            )

    def test_room_mapping_is_unique_per_connection_and_category(self):
        DistributionRoomTypeMapping.objects.create(
            connection=self.connection_a,
            room_category=self.category_a,
            external_room_type_id='remote-deluxe',
        )

        with self.assertRaises(ValidationError):
            DistributionRoomTypeMapping.objects.create(
                connection=self.connection_a,
                room_category=self.category_a,
                external_room_type_id='another-remote-deluxe',
            )

    def test_external_reservation_rejects_cross_tenant_booking(self):
        with self.assertRaises(ValidationError):
            ExternalReservation.objects.create(
                connection=self.connection_a,
                booking=self.booking_b,
                external_reservation_id='EXT-1',
            )

    def test_external_reservation_identity_is_scoped_to_connection(self):
        ExternalReservation.objects.create(
            connection=self.connection_a,
            booking=self.booking_a,
            external_reservation_id='EXT-1',
        )
        ExternalReservation.objects.create(
            connection=self.connection_b,
            booking=self.booking_b,
            external_reservation_id='EXT-1',
        )

        self.assertEqual(ExternalReservation.objects.count(), 2)

    def test_external_reservation_item_must_belong_to_same_booking(self):
        external_reservation = ExternalReservation.objects.create(
            connection=self.connection_a,
            booking=self.booking_a,
            external_reservation_id='EXT-1',
        )

        with self.assertRaises(ValidationError):
            ExternalReservationItem.objects.create(
                external_reservation=external_reservation,
                booking_item=self.booking_item_b,
                external_item_id='ITEM-1',
                external_room_type_id='ROOM-TYPE-1',
            )

    def test_external_reservation_protects_booking_history(self):
        ExternalReservation.objects.create(
            connection=self.connection_a,
            booking=self.booking_a,
            external_reservation_id='EXT-1',
        )

        with self.assertRaises(ProtectedError):
            self.booking_a.delete()

    def test_inbound_idempotency_is_unique_per_connection(self):
        values = {
            'idempotency_key': 'event-1',
            'external_reservation_id': 'EXT-1',
            'event_type': InboundEvent.EventType.RESERVATION_CREATED,
            'normalized_payload': {'external_reservation_id': 'EXT-1'},
        }
        InboundEvent.objects.create(connection=self.connection_a, **values)
        InboundEvent.objects.create(connection=self.connection_b, **values)

        with self.assertRaises(ValidationError):
            InboundEvent.objects.create(connection=self.connection_a, **values)

    def test_inbound_payload_must_be_an_object(self):
        with self.assertRaises(ValidationError):
            InboundEvent.objects.create(
                connection=self.connection_a,
                idempotency_key='event-list',
                event_type=InboundEvent.EventType.RESERVATION_CREATED,
                normalized_payload=['not', 'an', 'object'],
            )

    def test_outbound_job_rejects_cross_tenant_category(self):
        with self.assertRaises(ValidationError):
            OutboundSyncJob.objects.create(
                connection=self.connection_a,
                room_category=self.category_b,
                date_from=date(2026, 10, 10),
                date_to=date(2026, 10, 12),
            )

    def test_outbound_job_uses_exclusive_valid_date_range(self):
        with self.assertRaises(ValidationError):
            OutboundSyncJob.objects.create(
                connection=self.connection_a,
                room_category=self.category_a,
                date_from=date(2026, 10, 10),
                date_to=date(2026, 10, 10),
            )

        job = OutboundSyncJob.objects.create(
            connection=self.connection_a,
            room_category=self.category_a,
            date_from=date(2026, 10, 10),
            date_to=date(2026, 10, 12),
        )
        self.assertEqual(job.status, OutboundSyncJob.Status.PENDING)

    def test_audit_log_rejects_connection_from_another_hotel(self):
        with self.assertRaises(ValidationError):
            IntegrationAuditLog.objects.create(
                hotel=self.hotel_a,
                connection=self.connection_b,
                action=IntegrationAuditLog.Action.CONNECTION_UPDATED,
                summary='Invalid cross-tenant audit.',
            )
