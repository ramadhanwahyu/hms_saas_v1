from django.test import TestCase
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from core.models import Employee, Hotel, HotelSubscriptionPayment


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
