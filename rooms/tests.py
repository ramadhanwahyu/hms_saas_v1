from datetime import date
from decimal import Decimal

from django.test import TestCase

from bookings.models import Booking, BookingItem, Guest
from core.models import Hotel
from rooms.models import Room, RoomCategory
from rooms.services.availability import (
    AvailabilityError,
    assert_inventory_available,
    get_category_availability,
)


class CanonicalAvailabilityTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel A', address='Jakarta', phone='1', email='a@example.com'
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
            capacity=2,
        )
        self.room_101 = Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='101'
        )
        self.room_102 = Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='102'
        )

    def create_item(self, *, status='CONFIRMED', room=None, reference='BOOKING-1'):
        guest = Guest.objects.create(
            hotel=self.hotel, first_name=reference, phone=f'08{Booking.objects.count()}'
        )
        booking = Booking.objects.create(
            hotel=self.hotel,
            guest=guest,
            booking_reference=reference,
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
            status=status,
        )
        return BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=room,
            price_per_night=Decimal('300000'),
        )

    def availability(self):
        return get_category_availability(
            hotel=self.hotel,
            room_category=self.category,
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
        )

    def test_unassigned_booking_item_reduces_pooled_inventory(self):
        self.create_item(room=None)

        availability = self.availability()

        self.assertEqual([day.total_units for day in availability], [2, 2])
        self.assertEqual([day.reserved_units for day in availability], [1, 1])
        self.assertEqual([day.available_units for day in availability], [1, 1])

    def test_canceled_and_checked_out_bookings_do_not_consume_current_inventory(self):
        self.create_item(status='CANCELED', reference='CANCELED')
        self.create_item(status='CHECKED_OUT', reference='CHECKED-OUT')

        self.assertEqual([day.available_units for day in self.availability()], [2, 2])

    def test_availability_is_isolated_by_hotel(self):
        other_hotel = Hotel.objects.create(
            name='Hotel B', address='Bandung', phone='2', email='b@example.com'
        )
        other_category = RoomCategory.objects.create(
            hotel=other_hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
            capacity=2,
        )
        other_room = Room.objects.create(
            hotel=other_hotel, category=other_category, room_number='101'
        )
        other_guest = Guest.objects.create(
            hotel=other_hotel, first_name='Other', phone='0899'
        )
        other_booking = Booking.objects.create(
            hotel=other_hotel,
            guest=other_guest,
            booking_reference='OTHER-HOTEL',
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
            status='CONFIRMED',
        )
        BookingItem.objects.create(
            booking=other_booking,
            room_category=other_category,
            room=other_room,
            price_per_night=Decimal('300000'),
        )

        self.assertEqual([day.available_units for day in self.availability()], [2, 2])

    def test_capacity_validation_counts_assigned_and_unassigned_items(self):
        self.create_item(room=None)

        with self.assertRaises(AvailabilityError):
            assert_inventory_available(
                hotel=self.hotel,
                requested_category_ids=[self.category.id, self.category.id],
                check_in_date=date(2026, 9, 10),
                check_out_date=date(2026, 9, 12),
            )

    def test_maintenance_room_is_not_counted_as_sellable_inventory(self):
        self.room_102.operational_status = 'MAINTENANCE'
        self.room_102.save(update_fields=['operational_status'])

        availability = self.availability()

        self.assertEqual([day.total_units for day in availability], [1, 1])
