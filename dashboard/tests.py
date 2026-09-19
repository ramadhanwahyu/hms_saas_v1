from django.test import TestCase
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from core.models import Employee, Hotel, HotelSubscriptionPayment


class AccountFormValidationTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Form', active_until=timezone.localdate() + timedelta(days=31)
        )
        self.manager = User.objects.create_user(
            'form-manager', password='ValidPass-123', first_name='Manager'
        )
        Employee.objects.create(user=self.manager, hotel=self.hotel, role='MANAGER')
        self.client.force_login(self.manager)

    def test_empty_staff_form_stays_on_page_and_creates_nothing(self):
        response = self.client.post(reverse('dashboard:staff_add'), {})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'dashboard/staff_add.html')
        self.assertContains(response, 'Periksa kembali data yang ditandai di bawah.')
        self.assertContains(response, 'staff-name-error')
        self.assertContains(response, 'staff-username-error')
        self.assertEqual(Employee.objects.filter(hotel=self.hotel).count(), 1)

    def test_invalid_staff_form_preserves_safe_values_but_not_password(self):
        response = self.client.post(reverse('dashboard:staff_add'), {
            'first_name': 'Resepsionis Baru',
            'username': 'resepsionis-baru',
            'password': 'rahasia-yang-tidak-boleh-tampil',
            'role': 'BUKAN_ROLE',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="Resepsionis Baru"')
        self.assertContains(response, 'value="resepsionis-baru"')
        self.assertNotContains(response, 'rahasia-yang-tidak-boleh-tampil')
        self.assertFalse(User.objects.filter(username='resepsionis-baru').exists())

    def test_invalid_profile_info_stays_on_page_and_does_not_mutate_user(self):
        response = self.client.post(reverse('dashboard:profile'), {
            'action': 'update_info',
            'username': '',
            'first_name': 'Nama yang belum tersimpan',
            'email': 'bukan-email',
        })

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'dashboard/profile.html')
        self.assertContains(response, 'Username wajib diisi.')
        self.assertContains(response, 'Masukkan alamat email yang valid.')
        self.assertContains(response, 'value="Nama yang belum tersimpan"')
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.username, 'form-manager')
        self.assertEqual(self.manager.first_name, 'Manager')

    def test_empty_password_change_stays_on_profile_with_inline_errors(self):
        response = self.client.post(reverse('dashboard:profile'), {
            'action': 'change_password',
            'old_password': '', 'new_password1': '', 'new_password2': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Password belum diperbarui.')
        self.assertContains(response, 'old-password-error')

    def test_valid_staff_and_profile_forms_still_save(self):
        staff_response = self.client.post(reverse('dashboard:staff_add'), {
            'first_name': 'Resepsionis', 'username': 'resepsionis-valid',
            'password': 'StrongPass-456', 'role': 'FRONTDESK',
        })
        profile_response = self.client.post(reverse('dashboard:profile'), {
            'action': 'update_info', 'username': 'form-manager-baru',
            'first_name': 'Manager Baru', 'email': 'manager.baru@example.com',
        })

        self.assertRedirects(staff_response, reverse('dashboard:staff_list'))
        self.assertRedirects(profile_response, reverse('dashboard:profile'))
        staff = Employee.objects.get(user__username='resepsionis-valid')
        self.assertEqual(staff.hotel, self.hotel)
        self.assertEqual(staff.role, 'FRONTDESK')
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.username, 'form-manager-baru')


class HotelSubscriptionDisplayTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(name='Hotel Satu', active_until=timezone.localdate() + timedelta(days=31))
        self.other = Hotel.objects.create(name='Hotel Rahasia', active_until=timezone.localdate() + timedelta(days=365))
        self.manager = User.objects.create_user('subscription-manager')
        Employee.objects.create(user=self.manager, hotel=self.hotel, role='MANAGER')
        self.frontdesk = User.objects.create_user('subscription-frontdesk')
        Employee.objects.create(user=self.frontdesk, hotel=self.hotel, role='FRONTDESK')
        self.client.force_login(self.manager)
        self.url = reverse('dashboard:staff_list')

    def payment(self, hotel=None, **overrides):
        values = dict(hotel=hotel or self.hotel, plan='MONTHLY', duration_days=31,
                      amount=Decimal('1250000.50'), reference_number='LANGGANAN-A',
                      access_start_on=timezone.localdate(), access_end_on=self.hotel.active_until)
        values.update(overrides)
        return HotelSubscriptionPayment.objects.create(**values)

    def test_manager_sees_own_deadline_payments_and_void_history_only(self):
        self.payment()
        self.payment(status='VOIDED', voided_at=timezone.now(), void_reason='Referensi pembayaran duplikat')
        self.payment(hotel=self.other, reference_number='RAHASIA-B')
        response = self.client.get(self.url, {'hotel_id': self.other.id})
        self.assertContains(response, 'Masa aktif sampai')
        self.assertContains(response, '23.59 WIB')
        self.assertEqual(response.context['account_hotel'].active_until, self.hotel.active_until)
        self.assertContains(response, 'Rp 1.250.000,50')
        self.assertContains(response, 'LANGGANAN-A')
        self.assertContains(response, 'Referensi pembayaran duplikat')
        self.assertNotContains(response, 'RAHASIA-B')
        self.assertNotContains(response, 'Hotel Rahasia')
        self.assertNotContains(response, 'Void pembayaran')
        self.assertEqual(HotelSubscriptionPayment.objects.count(), 3)

    def test_history_is_paginated_and_other_hotel_cannot_change_count(self):
        for index in range(11):
            self.payment(reference_number=f'OWN-{index}')
        self.payment(hotel=self.other, reference_number='RAHASIA-B')
        response = self.client.get(self.url, {'payments_page': 2})
        self.assertEqual(response.context['payment_page'].paginator.count, 11)
        self.assertEqual(len(response.context['payment_page']), 1)
        self.assertNotContains(response, 'RAHASIA-B')

    def test_empty_history_and_unset_deadline_are_explicit(self):
        self.hotel.active_until = None
        self.hotel.save(update_fields=['active_until'])
        response = self.client.get(self.url)
        self.assertContains(response, 'Belum ditetapkan')
        self.assertContains(response, 'Belum ada pembayaran langganan tercatat.')

    def test_frontdesk_cannot_access_subscription_information(self):
        self.client.force_login(self.frontdesk)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_expired_account_keeps_existing_access_restriction(self):
        self.hotel.active_until = timezone.localdate() - timedelta(days=1)
        self.hotel.save(update_fields=['active_until'])
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_platform_admin_has_no_implicit_subscription_tenant(self):
        admin = User.objects.create_superuser('platform-subscription', 'platform@example.com', 'test-only')
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 302)

# Create your tests here.
