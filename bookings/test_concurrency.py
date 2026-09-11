"""Real row-lock regressions: intentionally skipped on SQLite."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless

from django.contrib.auth.models import User
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase

from bookings.models import Booking, Payment
from bookings.services.reservations import BookingLifecycleError, BookingLineInput, create_booking
from bookings.services.payments import BookingPaymentError, record_booking_payment
from core.models import Employee, Hotel
from rooms.models import Room, RoomCategory


@skipUnless(connection.vendor == 'postgresql', 'Memerlukan PostgreSQL dengan row locking nyata.')
class PostgreSQLConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(name='Race A', address='Jakarta', phone='1', email='a@example.com')
        self.other = Hotel.objects.create(name='Race B', address='Bandung', phone='2', email='b@example.com')
        self.user = User.objects.create_user('race-manager')
        Employee.objects.create(user=self.user, hotel=self.hotel, role='MANAGER')
        self.category = RoomCategory.objects.create(hotel=self.hotel, name='Standard', base_price=100, capacity=2)
        self.room = Room.objects.create(hotel=self.hotel, category=self.category, room_number='101')

    def race(self, operation):
        barrier = Barrier(2)

        def worker():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                operation()
                return 'accepted'
            except (BookingLifecycleError, BookingPaymentError):
                return 'rejected'
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            results = [future.result(timeout=40) for future in futures]
        self.assertCountEqual(results, ['accepted', 'rejected'])
        self.assertFalse(Booking.objects.filter(hotel=self.other).exists())

    def reserve(self, assigned=True):
        return create_booking(
            hotel=self.hotel, first_name='Race guest', phone='0801',
            check_in_date=date(2030, 1, 1), check_out_date=date(2030, 1, 2),
            lines=[BookingLineInput(room_category=self.category,
                                    room=self.room if assigned else None,
                                    price_per_night=Decimal('100'))],
        )

    def test_same_physical_room_cannot_be_double_booked(self):
        self.race(self.reserve)
        self.assertEqual(Booking.objects.filter(hotel=self.hotel).count(), 1)

    def test_last_pooled_unit_cannot_be_double_booked(self):
        self.race(lambda: self.reserve(assigned=False))
        self.assertEqual(Booking.objects.filter(hotel=self.hotel).count(), 1)

    def payment(self, booking_id, payment_type, amount=Decimal('100')):
        record_booking_payment(hotel=self.hotel, booking_id=booking_id, amount=amount,
                               payment_method='CASH', payment_type=payment_type,
                               actor=self.user, reason='Concurrent regression test')

    def test_parallel_payments_cannot_exceed_balance(self):
        self.reserve()
        booking_id = Booking.objects.get(hotel=self.hotel).id
        self.race(lambda: self.payment(booking_id, 'FULL'))
        self.assertEqual(Payment.objects.filter(booking_id=booking_id).count(), 1)

    def test_parallel_refunds_cannot_return_the_same_overpayment_twice(self):
        self.reserve()
        booking_id = Booking.objects.get(hotel=self.hotel).id
        self.payment(booking_id, 'FULL')
        Booking.objects.filter(id=booking_id).update(total_amount=Decimal('50'))
        self.race(lambda: self.payment(booking_id, 'REFUND', Decimal('50')))
        self.assertEqual(Payment.objects.filter(booking_id=booking_id, payment_type='REFUND').count(), 1)
