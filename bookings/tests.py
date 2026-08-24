from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from bookings.models import Booking, BookingItem, Guest, Payment
from core.models import Employee, Hotel
from rooms.models import Room, RoomCategory


class AddBookingValidationTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(name='Hotel A', address='Jakarta', phone='1', email='a@example.com')
        self.user = User.objects.create_user(username='staff', password='password123')
        Employee.objects.create(user=self.user, hotel=self.hotel)
        self.category = RoomCategory.objects.create(
            hotel=self.hotel, name='Standard', base_price=Decimal('250000'), capacity=2
        )
        self.room = Room.objects.create(hotel=self.hotel, category=self.category, room_number='101')
        self.client.force_login(self.user)
        self.url = reverse('bookings:add_booking')

    def payload(self, **overrides):
        data = {
            'first_name': 'Tamu',
            'phone': '08123456789',
            'check_in_date': '2026-09-10',
            'check_out_date': '2026-09-12',
            'room_id[]': [str(self.room.id)],
            'price_per_night[]': ['250000'],
            'guest_name[]': [''],
        }
        data.update(overrides)
        return data

    def assert_booking_rejected(self, **overrides):
        bookings_before = Booking.objects.count()
        response = self.client.post(self.url, self.payload(**overrides))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Booking.objects.count(), bookings_before)

    def test_rejects_invalid_date_range_without_creating_booking(self):
        self.assert_booking_rejected(check_out_date='2026-09-10')

    def test_rejects_non_ready_room_without_creating_booking(self):
        self.room.operational_status = 'MAINTENANCE'
        self.room.save()
        self.assert_booking_rejected()

    def test_rejects_duplicate_room_in_one_booking(self):
        self.assert_booking_rejected(
            **{
                'room_id[]': [str(self.room.id), str(self.room.id)],
                'price_per_night[]': ['250000', '250000'],
                'guest_name[]': ['', ''],
            }
        )

    def test_rejects_room_from_another_hotel_without_creating_booking(self):
        other_hotel = Hotel.objects.create(name='Hotel B', address='Bandung', phone='2', email='b@example.com')
        other_category = RoomCategory.objects.create(
            hotel=other_hotel, name='Deluxe', base_price=Decimal('300000'), capacity=2
        )
        other_room = Room.objects.create(hotel=other_hotel, category=other_category, room_number='201')
        self.assert_booking_rejected(**{'room_id[]': [str(other_room.id)]})

    def test_rejects_overlapping_booking(self):
        guest = Guest.objects.create(hotel=self.hotel, first_name='Existing', phone='0800')
        booking = Booking.objects.create(
            hotel=self.hotel, guest=guest, booking_reference='EXISTING',
            check_in_date='2026-09-11', check_out_date='2026-09-13',
        )
        BookingItem.objects.create(
            booking=booking, room_category=self.category, room=self.room,
            price_per_night=Decimal('250000'),
        )
        self.assert_booking_rejected()

    def test_rejects_invalid_price_without_creating_booking(self):
        self.assert_booking_rejected(**{'price_per_night[]': ['not-a-price']})

    def test_uses_check_in_date_from_calendar_link(self):
        response = self.client.get(self.url, {'check_in_date': '2026-10-15', 'room_id': self.room.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['today'], '2026-10-15')
        self.assertEqual(response.context['selected_room'].id, self.room.id)

    def test_creates_complete_booking_with_decimal_total(self):
        response = self.client.post(self.url, self.payload(**{
            'addon_name_0[]': ['Breakfast'],
            'addon_price_0[]': ['50000'],
            'addon_qty_0[]': ['2'],
        }))
        self.assertEqual(response.status_code, 302)
        booking = Booking.objects.get()
        self.assertEqual(booking.total_amount, Decimal('700000.00'))
        self.assertEqual(booking.items.count(), 1)
        self.assertEqual(booking.items.first().addons.count(), 1)

    def create_booking(self, status):
        guest = Guest.objects.create(hotel=self.hotel, first_name='Status Test', phone=f'08{status}')
        return Booking.objects.create(
            hotel=self.hotel,
            guest=guest,
            booking_reference=f'STATUS-{status}',
            check_in_date='2026-09-10',
            check_out_date='2026-09-12',
            status=status,
        )

    def test_check_in_requires_post(self):
        booking = self.create_booking('CONFIRMED')
        url = reverse('bookings:action_check_in', args=[booking.id])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CONFIRMED')

        response = self.client.post(url)
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CHECKED_IN')

    def test_check_out_requires_post(self):
        booking = self.create_booking('CHECKED_IN')
        url = reverse('bookings:action_check_out', args=[booking.id])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CHECKED_IN')

        response = self.client.post(url)
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CHECKED_OUT')

    def test_staff_status_toggle_requires_post(self):
        manager_user = User.objects.create_user(username='manager', password='password123')
        Employee.objects.create(user=manager_user, hotel=self.hotel, role='MANAGER')
        staff_user = User.objects.create_user(username='another-staff', password='password123')
        staff = Employee.objects.create(user=staff_user, hotel=self.hotel)
        self.client.force_login(manager_user)
        url = reverse('dashboard:staff_toggle_status', args=[staff.id])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)
        staff_user.refresh_from_db()
        self.assertTrue(staff_user.is_active)

        response = self.client.post(url)
        self.assertRedirects(response, reverse('dashboard:staff_list'))
        staff_user.refresh_from_db()
        self.assertFalse(staff_user.is_active)

    def create_charge_booking(self, total=Decimal('100000')):
        guest = Guest.objects.create(hotel=self.hotel, first_name='Payment Test', phone=f'09{Booking.objects.count()}')
        return Booking.objects.create(
            hotel=self.hotel,
            guest=guest,
            booking_reference=f'PAY-{Booking.objects.count()}',
            check_in_date='2026-09-10',
            check_out_date='2026-09-12',
            total_amount=total,
        )

    def payment_url(self, booking):
        return reverse('bookings:add_payment', args=[booking.id])

    def test_payment_requires_post(self):
        booking = self.create_charge_booking()
        response = self.client.get(self.payment_url(booking))
        self.assertEqual(response.status_code, 405)
        self.assertEqual(Payment.objects.count(), 0)

    def test_rejects_invalid_payment_choice(self):
        booking = self.create_charge_booking()
        response = self.client.post(self.payment_url(booking), {
            'amount': '100000', 'payment_type': 'INVALID', 'payment_method': 'CASH',
        })
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        self.assertEqual(Payment.objects.count(), 0)

    def test_rejects_payment_above_remaining_balance(self):
        booking = self.create_charge_booking()
        response = self.client.post(self.payment_url(booking), {
            'amount': '100001', 'payment_type': 'DP', 'payment_method': 'CASH',
        })
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        self.assertEqual(Payment.objects.count(), 0)

    def test_rejects_partial_payment_marked_as_full(self):
        booking = self.create_charge_booking()
        response = self.client.post(self.payment_url(booking), {
            'amount': '50000', 'payment_type': 'FULL', 'payment_method': 'TRANSFER',
        })
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        self.assertEqual(Payment.objects.count(), 0)

    def test_rejects_refund_above_net_payment(self):
        booking = self.create_charge_booking()
        Payment.objects.create(booking=booking, amount=Decimal('30000'), payment_type='DP', payment_method='CASH')
        response = self.client.post(self.payment_url(booking), {
            'amount': '30001', 'payment_type': 'REFUND', 'payment_method': 'CASH',
        })
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        self.assertEqual(Payment.objects.count(), 1)

    def test_records_valid_payment_and_refund(self):
        booking = self.create_charge_booking()
        response = self.client.post(self.payment_url(booking), {
            'amount': '50000', 'payment_type': 'DP', 'payment_method': 'QRIS',
        })
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CONFIRMED')

        response = self.client.post(self.payment_url(booking), {
            'amount': '20000', 'payment_type': 'REFUND', 'payment_method': 'TRANSFER',
        })
        self.assertRedirects(response, reverse('bookings:detail_booking', args=[booking.id]))
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(Payment.objects.filter(payment_type='REFUND').get().amount, Decimal('20000.00'))
