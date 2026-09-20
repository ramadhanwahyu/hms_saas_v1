from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse

from .models import Employee, Hotel, HotelAccountAudit, HotelSubscriptionPayment
from .services import (
    HotelLifecycleError,
    activate_hotel,
    archive_hotel,
    restore_archived_hotel,
    suspend_hotel,
    provision_hotel,
    normalize_legacy_access_until,
    record_subscription_payment,
    reset_primary_manager_password,
    update_hotel_profile,
    update_primary_manager,
    void_subscription_payment,
)


class LoginPageTests(TestCase):
    def test_login_page_has_accessible_operational_login_controls(self):
        response = self.client.get(reverse('login'), {'next': reverse('rooms:room_list')})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Masuk · Sohib Hotel')
        self.assertContains(response, 'class="login-layout"')
        self.assertContains(response, 'class="login-card"')
        self.assertContains(response, 'css/login.css')
        self.assertNotContains(response, 'images/backgorund.png')
        self.assertNotContains(response, 'class="login-capabilities"')
        self.assertNotContains(response, 'Fitur utama Sohib Hotel')
        self.assertContains(response, 'class="login-form" novalidate')
        self.assertContains(response, 'name="next" value="/rooms/"')
        self.assertContains(response, 'autocomplete="username"')
        self.assertContains(response, 'autocomplete="current-password"')
        self.assertContains(response, 'data-password-toggle')

    def test_invalid_login_preserves_username_without_rendering_password(self):
        response = self.client.post(reverse('login'), {
            'username': 'resepsionis',
            'password': 'password-salah',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Username atau password tidak sesuai.')
        self.assertContains(response, 'value="resepsionis"')
        self.assertNotContains(response, 'value="password-salah"')


class HotelAccountDomainTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Akun',
            address='Jakarta',
            phone='021-123456',
            email='akun@example.com',
            active_until=date(2026, 9, 30),
        )

    def test_active_until_is_inclusive_on_wib_operational_date(self):
        self.assertTrue(self.hotel.is_operational_on(date(2026, 9, 30)))
        self.assertFalse(self.hotel.is_operational_on(date(2026, 10, 1)))

    def test_suspension_disables_legacy_flag_and_operational_access(self):
        self.hotel.set_account_status(
            Hotel.AccountStatus.SUSPENDED,
            reason='Pembayaran menunggu verifikasi.',
        )

        self.assertFalse(self.hotel.is_active)
        self.assertFalse(self.hotel.is_operational_on(date(2026, 9, 1)))
        self.assertEqual(self.hotel.suspension_reason, 'Pembayaran menunggu verifikasi.')
        self.assertIsNotNone(self.hotel.suspended_at)

    def test_archived_hotel_never_has_operational_access(self):
        self.hotel.set_account_status(Hotel.AccountStatus.ARCHIVED, reason='Tutup usaha.')

        self.assertFalse(self.hotel.is_active)
        self.assertFalse(self.hotel.is_operational_on(date(2026, 9, 1)))
        self.assertEqual(self.hotel.archive_reason, 'Tutup usaha.')
        self.assertIsNotNone(self.hotel.archived_at)

    def test_account_audit_keeps_optional_platform_actor(self):
        actor = User.objects.create_superuser('platform-admin', 'admin@example.com', 'password123')
        audit = HotelAccountAudit.objects.create(
            hotel=self.hotel,
            actor=actor,
            action=HotelAccountAudit.Action.ACCOUNT_SUSPENDED,
            reason='Tunggakan pembayaran.',
            metadata={'previous_status': Hotel.AccountStatus.ACTIVE},
        )

        self.assertEqual(audit.hotel, self.hotel)
        self.assertEqual(audit.actor, actor)
        self.assertEqual(audit.metadata['previous_status'], Hotel.AccountStatus.ACTIVE)

    def test_expired_hotel_is_blocked_from_operational_endpoint(self):
        user = User.objects.create_user('expired-staff', password='password123')
        Employee.objects.create(user=user, hotel=self.hotel)
        self.hotel.active_until = date(2026, 8, 30)
        self.hotel.save(update_fields=('active_until',))
        self.client.force_login(user)

        response = self.client.get(reverse('rooms:room_list'))

        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            'Masa aktif akun hotel berakhir pada 30 Agustus 2026, 23.59 WIB.',
            status_code=403,
        )
        self.assertEqual(self.client.get(reverse('bookings:booking_list')).status_code, 403)

    def test_lifecycle_service_locks_state_and_creates_audit_trail(self):
        actor = User.objects.create_superuser('platform-life', 'life@example.com', 'password123')

        suspended = suspend_hotel(
            hotel_id=self.hotel.id,
            actor=actor,
            reason='Tunggakan pembayaran.',
        )
        self.assertEqual(suspended.account_status, Hotel.AccountStatus.SUSPENDED)
        self.assertFalse(suspended.is_active)
        self.assertEqual(
            suspended.account_audits.first().action,
            HotelAccountAudit.Action.ACCOUNT_SUSPENDED,
        )

        activated = activate_hotel(hotel_id=self.hotel.id, actor=actor)
        self.assertEqual(activated.account_status, Hotel.AccountStatus.ACTIVE)
        self.assertTrue(activated.is_active)

        archived = archive_hotel(
            hotel_id=self.hotel.id,
            actor=actor,
            reason='Hotel tutup permanen.',
        )
        self.assertEqual(archived.account_status, Hotel.AccountStatus.ARCHIVED)

        with self.assertRaises(HotelLifecycleError):
            activate_hotel(hotel_id=self.hotel.id, actor=actor)

        restored = restore_archived_hotel(hotel_id=self.hotel.id, actor=actor)
        self.assertEqual(restored.account_status, Hotel.AccountStatus.SUSPENDED)
        self.assertFalse(restored.is_active)

    def test_temporary_password_redirects_until_password_is_changed(self):
        user = User.objects.create_user('temporary-manager', password='PasswordSementara123!')
        employee = Employee.objects.create(
            user=user,
            hotel=self.hotel,
            role='MANAGER',
            must_change_password=True,
        )
        self.client.force_login(user)

        response = self.client.get(reverse('dashboard:dashboard'))
        self.assertRedirects(response, reverse('dashboard:temporary_password_change'))

        page_response = self.client.get(reverse('dashboard:temporary_password_change'))
        self.assertContains(page_response, 'Ganti password sementara')
        self.assertContains(page_response, 'Password sementara')

        response = self.client.post(reverse('dashboard:temporary_password_change'), {
            'old_password': 'PasswordSementara123!',
            'new_password1': 'PasswordBaruAman123!',
            'new_password2': 'PasswordBaruAman123!',
        })
        self.assertRedirects(response, reverse('dashboard:dashboard'))
        employee.refresh_from_db()
        user.refresh_from_db()
        self.assertFalse(employee.must_change_password)
        self.assertTrue(user.check_password('PasswordBaruAman123!'))

        response = self.client.get(reverse('rooms:room_list'))
        self.assertEqual(response.status_code, 200)

    def test_provisioning_creates_manager_temporary_password_and_31_day_access(self):
        actor = User.objects.create_superuser('platform-provision', 'platform@example.com', 'password123')
        hotel, manager = provision_hotel(
            actor=actor,
            hotel_data={'name': 'Hotel Baru', 'address': 'Surabaya', 'phone': '031-123', 'email': 'baru@example.com'},
            manager_data={'first_name': 'Manager Baru', 'email': 'manager@example.com', 'username': 'manager-baru', 'temporary_password': 'PasswordSementara123!'},
        )
        employee = Employee.objects.get(user=manager)
        self.assertEqual(employee.hotel, hotel)
        self.assertEqual(employee.role, 'MANAGER')
        self.assertTrue(employee.must_change_password)
        self.assertEqual(hotel.active_until, timezone.localdate() + timedelta(days=30))
        self.assertTrue(hotel.account_audits.filter(action=HotelAccountAudit.Action.HOTEL_CREATED).exists())

    def test_platform_hotel_pages_require_platform_superuser_without_employee(self):
        platform_user = User.objects.create_superuser('platform-only', 'only@example.com', 'password123')
        self.client.force_login(platform_user)
        self.assertEqual(self.client.get(reverse('dashboard:platform_hotel_list')).status_code, 200)

        manager = User.objects.create_superuser('hotel-superuser', 'hotel@example.com', 'password123')
        Employee.objects.create(user=manager, hotel=self.hotel, role='MANAGER')
        self.client.force_login(manager)
        self.assertEqual(self.client.get(reverse('dashboard:platform_hotel_list')).status_code, 403)

    def test_platform_hotel_filter_does_not_mix_lifecycle_statuses(self):
        platform_user = User.objects.create_superuser('platform-filter', 'filter@example.com', 'password123')
        archived = Hotel.objects.create(name='Hotel Arsip', address='Bogor', phone='0251', email='arsip@example.com',
            account_status=Hotel.AccountStatus.ARCHIVED, is_active=False)
        self.client.force_login(platform_user)
        response = self.client.get(reverse('dashboard:platform_hotel_list'), {'status': Hotel.AccountStatus.ARCHIVED})
        self.assertContains(response, archived.name)
        self.assertNotContains(response, self.hotel.name)

    def test_platform_admin_can_update_hotel_profile_with_audit(self):
        actor = User.objects.create_superuser('profile-platform', 'profile@example.com', 'password123')
        self.client.force_login(actor)

        response = self.client.post(reverse('dashboard:platform_hotel_manage', args=[self.hotel.id]), {
            'action': 'hotel',
            'hotel-name': 'Hotel Akun Baru',
            'hotel-address': 'Jakarta Selatan',
            'hotel-phone': '021-789',
            'hotel-email': 'baru@example.com',
        })

        self.assertRedirects(response, reverse('dashboard:platform_hotel_manage', args=[self.hotel.id]))
        self.hotel.refresh_from_db()
        self.assertEqual(self.hotel.name, 'Hotel Akun Baru')
        audit = self.hotel.account_audits.get(action=HotelAccountAudit.Action.HOTEL_UPDATED)
        self.assertEqual(audit.actor, actor)
        self.assertEqual(audit.metadata['changed_fields']['name']['before'], 'Hotel Akun')

    def test_platform_admin_can_update_manager_and_reset_temporary_password(self):
        actor = User.objects.create_superuser('manager-platform', 'manager-platform@example.com', 'password123')
        manager_user = User.objects.create_user('akun-manager', password='PasswordLamaAman123!')
        manager = Employee.objects.create(user=manager_user, hotel=self.hotel, role='MANAGER')
        self.client.force_login(actor)

        response = self.client.post(reverse('dashboard:platform_hotel_manage', args=[self.hotel.id]), {
            'action': 'manager',
            'manager-manager_name': 'Manager Utama',
            'manager-manager_email': 'utama@example.com',
            'manager-username': 'manager-utama',
        })
        self.assertRedirects(response, reverse('dashboard:platform_hotel_manage', args=[self.hotel.id]))
        manager_user.refresh_from_db()
        self.assertEqual(manager_user.username, 'manager-utama')
        self.assertEqual(manager_user.first_name, 'Manager Utama')

        response = self.client.post(reverse('dashboard:platform_hotel_manage', args=[self.hotel.id]), {
            'action': 'reset_password',
            'password-temporary_password': 'PasswordSementaraBaru123!',
            'password-confirm_reset': 'on',
        })
        self.assertRedirects(response, reverse('dashboard:platform_hotel_manage', args=[self.hotel.id]))
        manager.refresh_from_db(); manager_user.refresh_from_db()
        self.assertTrue(manager.must_change_password)
        self.assertTrue(manager_user.check_password('PasswordSementaraBaru123!'))
        audit = self.hotel.account_audits.filter(
            action=HotelAccountAudit.Action.MANAGER_PASSWORD_RESET,
        ).latest('id')
        self.assertEqual(audit.metadata, {'employee_id': manager.id})
        self.assertNotIn('PasswordSementaraBaru123!', str(audit.metadata))

        self.client.force_login(manager_user)
        self.assertRedirects(
            self.client.get(reverse('dashboard:dashboard')),
            reverse('dashboard:temporary_password_change'),
        )

    def test_manager_update_cannot_cross_hotel_boundary(self):
        actor = User.objects.create_superuser('boundary-platform', 'boundary@example.com', 'password123')
        other_hotel = Hotel.objects.create(name='Hotel Lain', address='Bandung', phone='022', email='lain@example.com')
        other_user = User.objects.create_user('manager-lain', password='PasswordLamaAman123!')
        other_manager = Employee.objects.create(user=other_user, hotel=other_hotel, role='MANAGER')

        with self.assertRaises(Employee.DoesNotExist):
            update_primary_manager(
                hotel_id=self.hotel.id, employee_id=other_manager.id, actor=actor,
                manager_data={'first_name': 'Tidak Boleh', 'email': 'x@example.com', 'username': 'tidak-boleh'},
            )
        other_user.refresh_from_db()
        self.assertEqual(other_user.username, 'manager-lain')

    def test_platform_hotel_list_is_paginated_and_filters_expired_access(self):
        actor = User.objects.create_superuser('list-platform', 'list@example.com', 'password123')
        expired = Hotel.objects.create(
            name='Hotel Kedaluwarsa', address='Bogor', phone='0251', email='expired@example.com',
            active_until=timezone.localdate() - timedelta(days=1),
        )
        for number in range(21):
            Hotel.objects.create(
                name=f'Hotel Halaman {number}', address='Jakarta', phone=f'021-{number}',
                email=f'page-{number}@example.com', active_until=timezone.localdate() + timedelta(days=31),
            )
        self.client.force_login(actor)

        response = self.client.get(reverse('dashboard:platform_hotel_list'), {'access': 'expired'})
        self.assertContains(response, expired.name)
        self.assertNotContains(response, 'Hotel Halaman 0')
        self.assertContains(response, 'Sudah berakhir')

        response = self.client.get(reverse('dashboard:platform_hotel_list'), {'page': 2})
        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual(len(response.context['hotels']), 3)

    def test_legacy_access_normalization_sets_payment_baseline_once_with_audit(self):
        actor = User.objects.create_superuser('legacy-platform', 'legacy@example.com', 'password123')
        legacy = Hotel.objects.create(name='Hotel Lama', address='Solo', phone='0271', email='lama@example.com')
        self.client.force_login(actor)

        response = self.client.post(reverse('dashboard:platform_hotel_normalize_access', args=[legacy.id]), {
            'active_until': '2026-10-31',
            'reason': 'Kontrak lama telah diverifikasi.',
        }, follow=True)
        self.assertRedirects(response, reverse('dashboard:platform_hotel_detail', args=[legacy.id]))
        self.assertContains(response, 'Masa aktif hotel lama berhasil ditetapkan.')
        legacy.refresh_from_db()
        self.assertEqual(legacy.active_until, date(2026, 10, 31))
        self.assertEqual(legacy.initial_access_until, date(2026, 10, 31))
        audit = legacy.account_audits.get(action=HotelAccountAudit.Action.LEGACY_ACCESS_NORMALIZED)
        self.assertEqual(audit.reason, 'Kontrak lama telah diverifikasi.')

        with self.assertRaises(HotelLifecycleError):
            normalize_legacy_access_until(
                hotel_id=legacy.id, actor=actor, active_until=date(2026, 11, 1),
                reason='Tidak boleh diubah ulang.',
            )

    def test_platform_flash_messages_do_not_cross_logout_and_hotel_login(self):
        platform_user = User.objects.create_superuser('flash-platform', 'flash-platform@example.com', 'password123')
        hotel_user = User.objects.create_user('flash-hotel', password='PasswordHotel123!')
        Employee.objects.create(user=hotel_user, hotel=self.hotel, role='MANAGER')
        legacy = Hotel.objects.create(name='Hotel Pesan Lama', address='Solo', phone='0271', email='pesan-lama@example.com')

        self.client.force_login(platform_user)
        response = self.client.post(reverse('dashboard:platform_hotel_normalize_access', args=[legacy.id]), {
            'active_until': '2026-10-31',
            'reason': 'Menyiapkan pengujian pesan sesi.',
        })
        self.assertRedirects(response, reverse('dashboard:platform_hotel_detail', args=[legacy.id]))
        self.client.post(reverse('logout'))
        response = self.client.post(reverse('login'), {
            'username': 'flash-hotel',
            'password': 'PasswordHotel123!',
        })
        self.assertRedirects(response, reverse('dashboard:dashboard'))
        response = self.client.get(reverse('dashboard:profile'))
        self.assertNotContains(response, 'Masa aktif hotel lama berhasil ditetapkan.')

    def test_subscription_payment_extends_active_period_by_fixed_plan_days(self):
        actor = User.objects.create_superuser('payment-platform', 'pay@example.com', 'password123')
        self.hotel.active_until = date(2026, 9, 30)
        self.hotel.save(update_fields=('active_until',))
        payment, hotel = record_subscription_payment(hotel_id=self.hotel.id, actor=actor,
            plan=HotelSubscriptionPayment.Plan.MONTHLY, amount=Decimal('250000'),
            payment_method=HotelSubscriptionPayment.PaymentMethod.TRANSFER)
        self.assertEqual(payment.duration_days, 31)
        self.assertEqual(hotel.active_until, date(2026, 10, 31))

    def test_void_payment_recalculates_access_from_remaining_ledger(self):
        actor = User.objects.create_superuser('void-platform', 'void@example.com', 'password123')
        start = timezone.localdate()
        self.hotel.initial_access_until = start + timedelta(days=30)
        self.hotel.active_until = self.hotel.initial_access_until
        self.hotel.save(update_fields=('initial_access_until', 'active_until'))
        first, _ = record_subscription_payment(hotel_id=self.hotel.id, actor=actor, plan=HotelSubscriptionPayment.Plan.MONTHLY,
            amount=Decimal('100000'), payment_method=HotelSubscriptionPayment.PaymentMethod.TRANSFER)
        second, hotel = record_subscription_payment(hotel_id=self.hotel.id, actor=actor, plan=HotelSubscriptionPayment.Plan.MONTHLY,
            amount=Decimal('100000'), payment_method=HotelSubscriptionPayment.PaymentMethod.TRANSFER)
        self.assertEqual(hotel.active_until, start + timedelta(days=92))
        void_subscription_payment(hotel_id=self.hotel.id, payment_id=first.id, actor=actor, reason='Duplikasi pembayaran.')
        hotel.refresh_from_db(); second.refresh_from_db(); first.refresh_from_db()
        self.assertEqual(first.status, HotelSubscriptionPayment.Status.VOIDED)
        self.assertEqual(hotel.active_until, start + timedelta(days=61))
        self.assertEqual(second.access_start_on, start + timedelta(days=31))

    def test_void_payment_endpoint_rejects_missing_reason(self):
        actor = User.objects.create_superuser('void-http', 'void-http@example.com', 'password123')
        payment, _ = record_subscription_payment(hotel_id=self.hotel.id, actor=actor,
            plan=HotelSubscriptionPayment.Plan.MONTHLY, amount=Decimal('100000'),
            payment_method=HotelSubscriptionPayment.PaymentMethod.TRANSFER)
        self.client.force_login(actor)
        response = self.client.post(reverse('dashboard:platform_subscription_payment_void', args=[self.hotel.id, payment.id]), {'reason': ''})
        self.assertRedirects(response, reverse('dashboard:platform_hotel_detail', args=[self.hotel.id]))
        payment.refresh_from_db()
        self.assertEqual(payment.status, HotelSubscriptionPayment.Status.RECORDED)

    def test_void_payment_endpoint_records_audit_and_recalculates_access(self):
        actor = User.objects.create_superuser('void-audit-platform', 'void-audit@example.com', 'password123')
        self.hotel.initial_access_until = timezone.localdate() + timedelta(days=30)
        self.hotel.active_until = self.hotel.initial_access_until
        self.hotel.save(update_fields=('initial_access_until', 'active_until'))
        payment, _ = record_subscription_payment(
            hotel_id=self.hotel.id, actor=actor,
            plan=HotelSubscriptionPayment.Plan.MONTHLY, amount=Decimal('100000'),
            payment_method=HotelSubscriptionPayment.PaymentMethod.TRANSFER,
        )
        self.client.force_login(actor)
        response = self.client.post(
            reverse('dashboard:platform_subscription_payment_void', args=[self.hotel.id, payment.id]),
            {'reason': 'Pembayaran tercatat dua kali.'},
        )
        self.assertRedirects(response, reverse('dashboard:platform_hotel_detail', args=[self.hotel.id]))
        payment.refresh_from_db(); self.hotel.refresh_from_db()
        self.assertEqual(payment.status, HotelSubscriptionPayment.Status.VOIDED)
        self.assertEqual(self.hotel.active_until, self.hotel.initial_access_until)
        self.assertTrue(self.hotel.account_audits.filter(
            action=HotelAccountAudit.Action.SUBSCRIPTION_PAYMENT_VOIDED,
            reason='Pembayaran tercatat dua kali.',
        ).exists())


class HotelSubscriptionPaymentModelTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Pembayaran',
            address='Bandung',
            phone='022-123456',
            email='bayar@example.com',
        )

    def test_monthly_package_requires_31_day_snapshot(self):
        payment = HotelSubscriptionPayment(
            hotel=self.hotel,
            plan=HotelSubscriptionPayment.Plan.MONTHLY,
            duration_days=372,
            amount=Decimal('250000.00'),
        )

        with self.assertRaises(ValidationError):
            payment.full_clean()

    def test_annual_package_accepts_372_day_snapshot(self):
        payment = HotelSubscriptionPayment(
            hotel=self.hotel,
            plan=HotelSubscriptionPayment.Plan.ANNUAL,
            duration_days=372,
            amount=Decimal('2500000.00'),
        )

        payment.full_clean()

    def test_voided_payment_requires_time_and_reason(self):
        payment = HotelSubscriptionPayment(
            hotel=self.hotel,
            plan=HotelSubscriptionPayment.Plan.MONTHLY,
            duration_days=31,
            amount=Decimal('250000.00'),
            status=HotelSubscriptionPayment.Status.VOIDED,
        )

        with self.assertRaises(ValidationError):
            payment.full_clean()

        payment.voided_at = timezone.now()
        payment.void_reason = 'Duplikasi pencatatan pembayaran.'
        payment.full_clean()

    def test_database_rejects_non_positive_payment_amount(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                HotelSubscriptionPayment.objects.create(
                    hotel=self.hotel,
                    plan=HotelSubscriptionPayment.Plan.MONTHLY,
                    duration_days=31,
                    amount=Decimal('0.00'),
                )


class PlatformAdministrationBoundaryTests(TestCase):
    def test_django_admin_is_not_exposed_as_domain_bypass(self):
        platform_admin = User.objects.create_superuser(
            'technical-platform', 'technical@example.com', 'password123'
        )
        self.client.force_login(platform_admin)

        response = self.client.get('/admin/')

        self.assertEqual(response.status_code, 404)

    def test_manager_cannot_toggle_staff_from_another_hotel(self):
        hotel = Hotel.objects.create(
            name='Hotel Manager', address='Jakarta', phone='1', email='manager@example.com'
        )
        other_hotel = Hotel.objects.create(
            name='Hotel Lain', address='Bandung', phone='2', email='lain@example.com'
        )
        manager_user = User.objects.create_user('boundary-manager', password='password123')
        Employee.objects.create(user=manager_user, hotel=hotel, role='MANAGER')
        other_user = User.objects.create_user('other-staff', password='password123')
        other_employee = Employee.objects.create(
            user=other_user, hotel=other_hotel, role='FRONTDESK'
        )
        self.client.force_login(manager_user)

        response = self.client.post(reverse(
            'dashboard:staff_toggle_status', args=[other_employee.id]
        ))

        self.assertEqual(response.status_code, 404)
        other_user.refresh_from_db()
        self.assertTrue(other_user.is_active)
