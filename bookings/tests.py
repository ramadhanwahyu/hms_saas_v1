from datetime import date, timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from bookings.models import Booking, BookingItem, Guest, Payment
from bookings.services import (
    BookingAddonInput,
    BookingLifecycleError,
    BookingLineInput,
    cancel_booking,
    create_booking,
    reschedule_booking,
    transition_booking,
)
from core.models import Employee, Hotel
from core.services import operational_date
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

    def test_rejects_check_in_before_operational_date(self):
        self.assert_booking_rejected(check_in_date='2000-01-01', check_out_date='2000-01-02')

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

    def test_edit_page_displays_total_in_rupiah_format(self):
        booking = self.create_booking('PENDING')
        booking.total_amount = Decimal('450000')
        booking.save(update_fields=['total_amount'])

        response = self.client.get(reverse('bookings:edit_booking', args=[booking.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rp 450.000')

    def test_booking_list_searches_and_displays_room_number(self):
        booking = self.create_booking('PENDING')
        booking.total_amount = Decimal('450000')
        booking.save(update_fields=['total_amount'])
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('250000'),
        )

        response = self.client.get(reverse('bookings:booking_list'), {'q': self.room.room_number})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.room.room_number)
        self.assertContains(response, 'Rp 450.000')

    def test_detail_page_displays_booking_summary_in_rupiah(self):
        booking = self.create_booking('CONFIRMED')
        booking.total_amount = Decimal('450000')
        booking.save(update_fields=['total_amount'])
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('225000'),
        )

        response = self.client.get(reverse('bookings:detail_booking', args=[booking.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rp 450.000')
        self.assertContains(response, 'value="450.000"')
        self.assertContains(response, 'Check-in tamu')

    def test_thermal_invoice_displays_rupiah_format(self):
        booking = self.create_booking('CONFIRMED')
        booking.total_amount = Decimal('450000')
        booking.save(update_fields=['total_amount'])
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('450000'),
        )

        response = self.client.get(reverse('bookings:invoice_thermal', args=[booking.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rp 450.000')
        self.assertNotContains(response, 'BUKTI RESERVASI')

    def test_pdf_invoice_is_generated_for_booking(self):
        booking = self.create_booking('CONFIRMED')
        booking.total_amount = Decimal('450000')
        booking.save(update_fields=['total_amount'])
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('450000'),
        )

        response = self.client.get(reverse('bookings:invoice_pdf', args=[booking.id]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_monthly_report_displays_formatted_rupiah_values(self):
        employee = self.user.employee
        employee.role = 'MANAGER'
        employee.save(update_fields=['role'])
        booking = self.create_booking('CONFIRMED')
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('250000'),
        )

        response = self.client.get(
            reverse('bookings:monthly_report'),
            {'month': 9, 'year': 2026},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Laporan bulanan')
        self.assertContains(response, 'Rp 500.000')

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

    def test_staff_pages_use_redesigned_layout(self):
        manager_user = User.objects.create_user(username='manager-layout', password='password123')
        Employee.objects.create(user=manager_user, hotel=self.hotel, role='MANAGER')
        self.client.force_login(manager_user)

        list_response = self.client.get(reverse('dashboard:staff_list'))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'staff-list-card')
        self.assertContains(list_response, 'staff-table')

        add_response = self.client.get(reverse('dashboard:staff_add'))
        self.assertEqual(add_response.status_code, 200)
        self.assertContains(add_response, 'staff-form-section-label')
        self.assertContains(add_response, 'id="staff-role"')

    def test_profile_page_uses_full_name_label(self):
        response = self.client.get(reverse('dashboard:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Nama Lengkap')
        self.assertContains(response, 'profile-access-summary')
        self.assertContains(response, 'profile-password-form')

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

    def test_dashboard_counts_only_unoccupied_ready_rooms_as_available(self):
        Room.objects.create(
            hotel=self.hotel,
            category=self.category,
            room_number='102',
            operational_status='MAINTENANCE',
        )
        response = self.client.get(reverse('dashboard:dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['available_rooms'], 1)
        self.assertEqual(response.context['occupied_rooms'], 0)

    def test_dashboard_counts_unassigned_booking_item_as_reserved_inventory(self):
        booking = self.create_booking('CONFIRMED')
        current_operational_date = operational_date()
        booking.check_in_date = current_operational_date
        booking.check_out_date = current_operational_date + timedelta(days=1)
        booking.save(update_fields=['check_in_date', 'check_out_date'])
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=None,
            price_per_night=Decimal('250000'),
        )

        response = self.client.get(reverse('dashboard:dashboard'))

        self.assertEqual(response.context['available_rooms'], 0)
        self.assertEqual(response.context['occupied_rooms'], 1)

    def test_calendar_uses_booking_status_not_current_operational_status(self):
        dirty_room = Room.objects.create(
            hotel=self.hotel,
            category=self.category,
            room_number='102',
            operational_status='DIRTY',
        )
        response = self.client.get(reverse('bookings:booking_calendar'), {'year': 2026, 'month': 9})
        self.assertEqual(response.status_code, 200)
        dirty_data = next(row for row in response.context['room_grid'] if row['room'].id == dirty_room.id)
        self.assertTrue(all(day['status'] == 'green' for day in dirty_data['days']))
        self.assertEqual(dirty_data['days'][0]['weekday_label'], 'Sel')
        self.assertContains(response, f'?room_id={dirty_room.id}&amp;check_in_date=')
        self.assertContains(response, 'booking-calendar-table')
        self.assertContains(response, 'booking-calendar-category-divider')
        self.assertContains(response, 'data-calendar-focus')
        self.assertContains(response, 'data-calendar-top-scroll')

    def test_room_lists_order_by_category_then_room_number(self):
        deluxe = RoomCategory.objects.create(
            hotel=self.hotel, name='Deluxe', base_price=Decimal('350000'), capacity=2
        )
        deluxe_room = Room.objects.create(hotel=self.hotel, category=deluxe, room_number='201')
        standard_room = Room.objects.create(hotel=self.hotel, category=self.category, room_number='102')
        expected_room_numbers = ['201', '101', '102']

        room_list_response = self.client.get(reverse('rooms:room_list'))
        self.assertEqual(
            [room.room_number for room in room_list_response.context['rooms']],
            expected_room_numbers,
        )
        self.assertEqual(
            [group['category'].name for group in room_list_response.context['room_groups']],
            ['Deluxe', 'Standard'],
        )
        self.assertEqual(
            [room.room_number for room in room_list_response.context['room_groups'][1]['rooms']],
            ['101', '102'],
        )
        self.assertContains(room_list_response, 'Tarif dasar Rp 250.000')

        category_list_response = self.client.get(reverse('rooms:category_list'))
        self.assertContains(category_list_response, 'Rp 250.000')
        self.assertContains(category_list_response, 'Rp 350.000')

        add_response = self.client.get(reverse('bookings:add_booking'))
        self.assertEqual(
            [room.room_number for room in add_response.context['available_rooms']],
            expected_room_numbers,
        )

        calendar_response = self.client.get(
            reverse('bookings:booking_calendar'), {'year': 2026, 'month': 9}
        )
        self.assertEqual(
            [row['room'].room_number for row in calendar_response.context['room_grid']],
            expected_room_numbers,
        )

        dashboard_response = self.client.get(reverse('dashboard:dashboard'))
        self.assertEqual(
            [room['number'] for room in dashboard_response.context['room_grid']],
            expected_room_numbers,
        )

        booking = self.create_booking('CONFIRMED')
        BookingItem.objects.create(
            booking=booking, room_category=self.category, room=standard_room,
            price_per_night=Decimal('250000'),
        )
        BookingItem.objects.create(
            booking=booking, room_category=deluxe, room=deluxe_room,
            price_per_night=Decimal('350000'),
        )
        booking_list_response = self.client.get(reverse('bookings:booking_list'))
        displayed_booking = next(
            item for item in booking_list_response.context['page_obj'].object_list
            if item.pk == booking.pk
        )
        self.assertEqual(
            [item.room.room_number for item in displayed_booking.items.all()], ['201', '102']
        )

        detail_response = self.client.get(reverse('bookings:detail_booking', args=[booking.id]))
        self.assertEqual(
            [item['item'].room.room_number for item in detail_response.context['enhanced_items']],
            ['201', '102'],
        )

    def test_category_form_uses_rupiah_display_input(self):
        response = self.client.get(reverse('rooms:category_edit', args=[self.category.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="base-price-display"')
        self.assertContains(response, 'inputmode="numeric"')
        self.assertContains(response, 'id="base-price-value"')

    def test_room_form_displays_formatted_category_prices(self):
        response = self.client.get(reverse('rooms:room_add'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rp 250.000')
        self.assertContains(response, 'room-form-section-label')

    def test_category_with_booking_history_cannot_be_deleted(self):
        historical_category = RoomCategory.objects.create(
            hotel=self.hotel, name='Historical', base_price=Decimal('300000'), capacity=2
        )
        booking = self.create_charge_booking()
        BookingItem.objects.create(
            booking=booking,
            room_category=historical_category,
            price_per_night=Decimal('300000'),
        )
        url = reverse('rooms:category_delete', args=[historical_category.id])

        response = self.client.post(url)
        self.assertRedirects(response, reverse('rooms:category_list'))
        self.assertTrue(RoomCategory.objects.filter(id=historical_category.id).exists())

    def test_superuser_without_employee_uses_platform_dashboard(self):
        developer = User.objects.create_superuser(username='developer', password='password123', email='dev@example.com')
        self.client.force_login(developer)

        response = self.client.get(reverse('dashboard:dashboard'))
        self.assertTemplateUsed(response, 'dashboard/platform_admin.html')
        self.assertContains(response, 'Mode Administrasi Platform')

        response = self.client.get(reverse('bookings:booking_list'))
        self.assertRedirects(response, reverse('dashboard:dashboard'))

    def test_user_without_employee_is_redirected_from_hotel_views(self):
        unassigned_user = User.objects.create_user(username='unassigned', password='password123')
        self.client.force_login(unassigned_user)
        response = self.client.get(reverse('rooms:room_list'))
        self.assertRedirects(response, reverse('dashboard:dashboard'))


class BookingLifecycleServiceTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Lifecycle Hotel', address='Jakarta', phone='1', email='life@example.com'
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
            capacity=2,
        )
        self.room = Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='101'
        )

    def line(self, room=None):
        return BookingLineInput(
            room_category=self.category,
            room=self.room if room is None else room,
            price_per_night=Decimal('300000'),
            addons=(
                BookingAddonInput(name='Breakfast', price=Decimal('50000'), qty=2),
            ),
        )

    def create_service_booking(self, **overrides):
        values = {
            'hotel': self.hotel,
            'first_name': 'Tamu Lifecycle',
            'phone': '0811111111',
            'check_in_date': date(2026, 10, 10),
            'check_out_date': date(2026, 10, 12),
            'lines': [self.line()],
        }
        values.update(overrides)
        return create_booking(**values)

    def test_create_booking_uses_decimal_snapshot_total(self):
        booking = self.create_service_booking()

        self.assertEqual(booking.total_amount, Decimal('800000'))
        self.assertEqual(booking.items.count(), 1)
        self.assertEqual(booking.items.get().addons.count(), 1)

    def test_service_allows_booking_item_without_physical_room(self):
        line = BookingLineInput(
            room_category=self.category,
            room=None,
            price_per_night=Decimal('300000'),
            addons=(
                BookingAddonInput(name='Breakfast', price=Decimal('50000'), qty=1),
            ),
        )

        booking = self.create_service_booking(lines=[line])

        self.assertIsNone(booking.items.get().room)
        self.assertIn('Deluxe', str(booking.items.get().addons.get()))

    def test_reschedule_rejects_overlap_and_preserves_original_dates(self):
        booking = self.create_service_booking()
        self.create_service_booking(
            phone='0822222222',
            check_in_date=date(2026, 10, 14),
            check_out_date=date(2026, 10, 16),
            lines=[self.line()],
        )

        with self.assertRaises(BookingLifecycleError):
            reschedule_booking(
                hotel=self.hotel,
                booking_id=booking.id,
                check_in_date=date(2026, 10, 14),
                check_out_date=date(2026, 10, 16),
            )

        booking.refresh_from_db()
        self.assertEqual(booking.check_in_date, date(2026, 10, 10))
        self.assertEqual(booking.check_out_date, date(2026, 10, 12))

    def test_cancel_preserves_booking_items_and_payments(self):
        booking = self.create_service_booking()
        Payment.objects.create(
            booking=booking,
            amount=Decimal('100000'),
            payment_method='CASH',
            payment_type='DP',
        )

        cancel_booking(hotel=self.hotel, booking_id=booking.id)

        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CANCELED')
        self.assertEqual(booking.items.count(), 1)
        self.assertEqual(booking.payments.count(), 1)

    def test_invalid_status_transition_is_rejected(self):
        booking = self.create_service_booking()

        with self.assertRaises(BookingLifecycleError):
            transition_booking(
                hotel=self.hotel,
                booking_id=booking.id,
                target_status='CHECKED_IN',
            )

        booking.refresh_from_db()
        self.assertEqual(booking.status, 'PENDING')

    def test_cancel_view_keeps_booking_history(self):
        user = User.objects.create_user(username='lifecycle-staff', password='password123')
        Employee.objects.create(user=user, hotel=self.hotel)
        booking = self.create_service_booking()
        self.client.force_login(user)

        response = self.client.post(reverse('bookings:cancel_booking', args=[booking.id]))

        self.assertRedirects(response, reverse('bookings:booking_list'))
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'CANCELED')
        self.assertTrue(booking.items.exists())
