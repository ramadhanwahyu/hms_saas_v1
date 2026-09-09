from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Hotel(models.Model):
    class AccountStatus(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Aktif'
        SUSPENDED = 'SUSPENDED', 'Ditangguhkan'
        ARCHIVED = 'ARCHIVED', 'Diarsipkan'

    name = models.CharField(max_length=255)
    address = models.TextField()
    phone = models.CharField(max_length=20)
    email = models.EmailField()
    # Kept temporarily for compatibility with the existing integration code.
    # New account lifecycle code must use account_status and is_operational_on().
    is_active = models.BooleanField(default=True)
    account_status = models.CharField(
        max_length=20,
        choices=AccountStatus.choices,
        default=AccountStatus.ACTIVE,
        db_index=True,
    )
    active_until = models.DateField(
        null=True,
        blank=True,
        help_text='Tanggal terakhir akses operasional; berlaku sampai 23.59.59 WIB.',
    )
    initial_access_until = models.DateField(
        null=True,
        blank=True,
        help_text='Batas akses awal sebelum perpanjangan pembayaran pertama.',
    )
    suspended_at = models.DateTimeField(null=True, blank=True)
    suspension_reason = models.TextField(blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archive_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=('account_status', 'active_until'),
                name='hotel_account_access_idx',
            ),
        ]

    def is_operational_on(self, access_date=None):
        """Return whether the hotel may use operational HMS features on a WIB date."""
        if not self.is_active or self.account_status != self.AccountStatus.ACTIVE:
            return False
        access_date = access_date or timezone.localdate()
        return self.active_until is None or access_date <= self.active_until

    def set_account_status(self, status, *, reason=''):
        """Set lifecycle state while keeping the legacy integration flag in sync."""
        self.account_status = status
        self.is_active = status == self.AccountStatus.ACTIVE
        if status == self.AccountStatus.SUSPENDED:
            self.suspended_at = timezone.now()
            self.suspension_reason = reason
        elif status == self.AccountStatus.ARCHIVED:
            self.archived_at = timezone.now()
            self.archive_reason = reason

    def __str__(self):
        return self.name


class HotelAccountAudit(models.Model):
    class Action(models.TextChoices):
        HOTEL_CREATED = 'HOTEL_CREATED', 'Hotel dibuat'
        HOTEL_UPDATED = 'HOTEL_UPDATED', 'Data hotel diperbarui'
        MANAGER_UPDATED = 'MANAGER_UPDATED', 'Data manager diperbarui'
        MANAGER_PASSWORD_RESET = 'MANAGER_PASSWORD_RESET', 'Password manager direset'
        LEGACY_ACCESS_NORMALIZED = 'LEGACY_ACCESS_NORMALIZED', 'Masa aktif awal ditetapkan'
        ACCOUNT_ACTIVATED = 'ACCOUNT_ACTIVATED', 'Akun diaktifkan'
        ACCOUNT_SUSPENDED = 'ACCOUNT_SUSPENDED', 'Akun ditangguhkan'
        HOTEL_ARCHIVED = 'HOTEL_ARCHIVED', 'Hotel diarsipkan'
        HOTEL_RESTORED = 'HOTEL_RESTORED', 'Hotel dipulihkan'
        SUBSCRIPTION_PAYMENT_RECORDED = 'SUBSCRIPTION_PAYMENT_RECORDED', 'Pembayaran langganan dicatat'
        SUBSCRIPTION_PAYMENT_VOIDED = 'SUBSCRIPTION_PAYMENT_VOIDED', 'Pembayaran langganan divoid'

    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.PROTECT,
        related_name='account_audits',
    )
    action = models.CharField(max_length=40, choices=Action.choices)
    actor = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='hotel_account_audits',
    )
    reason = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')
        indexes = [
            models.Index(fields=('hotel', 'created_at'), name='hotel_audit_timeline_idx'),
        ]

    def __str__(self):
        return f'{self.hotel} - {self.get_action_display()}'


class HotelSubscriptionPayment(models.Model):
    class Plan(models.TextChoices):
        MONTHLY = 'MONTHLY', 'Bulanan (31 hari)'
        ANNUAL = 'ANNUAL', 'Tahunan (372 hari)'

    class Status(models.TextChoices):
        RECORDED = 'RECORDED', 'Tercatat'
        VOIDED = 'VOIDED', 'Void'

    class PaymentMethod(models.TextChoices):
        CASH = 'CASH', 'Tunai'
        TRANSFER = 'TRANSFER', 'Transfer bank'
        QRIS = 'QRIS', 'QRIS'
        CARD = 'CARD', 'Kartu'
        OTHER = 'OTHER', 'Lainnya'

    PLAN_DAYS = {
        Plan.MONTHLY: 31,
        Plan.ANNUAL: 372,
    }

    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.PROTECT,
        related_name='subscription_payments',
    )
    plan = models.CharField(max_length=20, choices=Plan.choices)
    duration_days = models.PositiveSmallIntegerField(
        help_text='Snapshot durasi paket saat pembayaran dicatat.',
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.TRANSFER,
    )
    reference_number = models.CharField(max_length=100, blank=True)
    paid_at = models.DateTimeField(default=timezone.now)
    access_start_on = models.DateField(null=True, blank=True)
    access_end_on = models.DateField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='recorded_hotel_subscription_payments',
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.RECORDED,
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='voided_hotel_subscription_payments',
    )
    void_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('paid_at', 'id')
        constraints = [
            models.CheckConstraint(
                condition=Q(duration_days__in=(31, 372)),
                name='subscription_payment_allowed_duration',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name='subscription_payment_positive_amount',
            ),
        ]
        indexes = [
            models.Index(fields=('hotel', 'status', 'paid_at'), name='hotel_sub_pay_timeline_idx'),
        ]

    def clean(self):
        expected_days = self.PLAN_DAYS.get(self.plan)
        if expected_days and self.duration_days != expected_days:
            raise ValidationError({
                'duration_days': f'Paket {self.get_plan_display()} harus berdurasi {expected_days} hari.'
            })
        if self.status == self.Status.VOIDED:
            if not self.voided_at:
                raise ValidationError({'voided_at': 'Waktu void wajib diisi.'})
            if not self.void_reason.strip():
                raise ValidationError({'void_reason': 'Alasan void wajib diisi.'})

    def __str__(self):
        return f'{self.hotel} - {self.get_plan_display()} - {self.amount}'

class Employee(models.Model):
    ROLE_CHOICES = (
        ('MANAGER', 'Owner / Manager'),
        ('FRONTDESK', 'Front Desk / Staf'),
    )

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='employees')
    position = models.CharField(max_length=100, blank=True, null=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='FRONTDESK')
    must_change_password = models.BooleanField(
        default=False,
        help_text='Wajib mengganti password sementara sebelum membuka operasional hotel.',
    )

    def is_manager(self):
        return self.role == 'MANAGER' or self.user.is_superuser

    def __str__(self):
        return f"{self.user.username} - {self.hotel.name}"
