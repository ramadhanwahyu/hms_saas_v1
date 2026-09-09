from datetime import timedelta

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from core.models import Employee, Hotel, HotelAccountAudit, HotelSubscriptionPayment


class HotelLifecycleError(ValueError):
    pass


def provision_hotel(*, actor, hotel_data, manager_data):
    with transaction.atomic():
        start_date = timezone.localdate()
        hotel = Hotel.objects.create(**hotel_data, account_status=Hotel.AccountStatus.ACTIVE,
            is_active=True, active_until=start_date + timedelta(days=30), initial_access_until=start_date + timedelta(days=30))
        manager = User.objects.create_user(username=manager_data['username'], password=manager_data['temporary_password'],
            first_name=manager_data['first_name'], email=manager_data['email'])
        Employee.objects.create(user=manager, hotel=hotel, role='MANAGER', must_change_password=True)
        _audit(hotel=hotel, actor=actor, action=HotelAccountAudit.Action.HOTEL_CREATED,
            metadata={'active_until': hotel.active_until.isoformat(), 'initial_manager_id': manager.id})
        return hotel, manager


def update_hotel_profile(*, hotel_id, actor, hotel_data):
    """Update platform-owned hotel profile and retain a concise audit diff."""
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        changed = {}
        for field in ('name', 'address', 'phone', 'email'):
            value = hotel_data[field]
            if getattr(hotel, field) != value:
                changed[field] = {'before': getattr(hotel, field), 'after': value}
                setattr(hotel, field, value)
        if changed:
            hotel.save(update_fields=tuple(changed))
            _audit(hotel=hotel, actor=actor, action=HotelAccountAudit.Action.HOTEL_UPDATED,
                   metadata={'changed_fields': changed})
        return hotel, bool(changed)


def update_primary_manager(*, hotel_id, employee_id, actor, manager_data):
    """Edit only a manager belonging to the selected platform hotel."""
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        employee = Employee.objects.select_for_update().select_related('user').get(
            pk=employee_id, hotel=hotel, role='MANAGER',
        )
        user = employee.user
        changed = {}
        fields = {
            'first_name': manager_data['first_name'],
            'email': manager_data['email'],
            'username': manager_data['username'],
        }
        for field, value in fields.items():
            if getattr(user, field) != value:
                changed[field] = {'before': getattr(user, field), 'after': value}
                setattr(user, field, value)
        if changed:
            user.save(update_fields=tuple(changed))
            _audit(hotel=hotel, actor=actor, action=HotelAccountAudit.Action.MANAGER_UPDATED,
                   metadata={'employee_id': employee.id, 'changed_fields': changed})
        return employee, bool(changed)


def reset_primary_manager_password(*, hotel_id, employee_id, actor, temporary_password):
    """Issue a new temporary password without exposing it in audit records."""
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        employee = Employee.objects.select_for_update().select_related('user').get(
            pk=employee_id, hotel=hotel, role='MANAGER',
        )
        employee.user.set_password(temporary_password)
        employee.user.save(update_fields=('password',))
        if not employee.must_change_password:
            employee.must_change_password = True
            employee.save(update_fields=('must_change_password',))
        _audit(hotel=hotel, actor=actor, action=HotelAccountAudit.Action.MANAGER_PASSWORD_RESET,
               metadata={'employee_id': employee.id})
        return employee


def normalize_legacy_access_until(*, hotel_id, actor, active_until, reason):
    """Assign an explicit entitlement baseline to a legacy hotel exactly once."""
    reason = _require_reason(reason)
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        if hotel.active_until is not None or hotel.initial_access_until is not None:
            raise HotelLifecycleError('Masa aktif hotel ini sudah ditetapkan sebelumnya.')
        if hotel.subscription_payments.exists():
            raise HotelLifecycleError('Hotel dengan riwayat pembayaran tidak dapat dinormalisasi melalui alur ini.')
        hotel.active_until = active_until
        hotel.initial_access_until = active_until
        hotel.save(update_fields=('active_until', 'initial_access_until'))
        _audit(
            hotel=hotel,
            actor=actor,
            action=HotelAccountAudit.Action.LEGACY_ACCESS_NORMALIZED,
            reason=reason,
            metadata={'active_until': active_until.isoformat()},
        )
        return hotel


def record_subscription_payment(*, hotel_id, actor, plan, amount, payment_method, reference_number=''):
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        if hotel.account_status == Hotel.AccountStatus.ARCHIVED:
            raise HotelLifecycleError('Hotel yang diarsipkan tidak dapat menerima pembayaran baru.')
        if plan not in HotelSubscriptionPayment.PLAN_DAYS:
            raise HotelLifecycleError('Paket langganan tidak valid.')
        if amount <= 0:
            raise HotelLifecycleError('Nominal pembayaran harus lebih dari nol.')
        if payment_method not in HotelSubscriptionPayment.PaymentMethod.values:
            raise HotelLifecycleError('Metode pembayaran tidak valid.')
        days = HotelSubscriptionPayment.PLAN_DAYS[plan]
        previous_until = hotel.active_until
        if hotel.initial_access_until is None:
            hotel.initial_access_until = previous_until
            hotel.save(update_fields=('initial_access_until',))
        payment = HotelSubscriptionPayment.objects.create(hotel=hotel, plan=plan, duration_days=days,
            amount=amount, payment_method=payment_method, reference_number=reference_number,
            recorded_by=actor)
        _recalculate_access_until(hotel)
        _audit(hotel=hotel, actor=actor, action=HotelAccountAudit.Action.SUBSCRIPTION_PAYMENT_RECORDED,
            metadata={'payment_id': payment.id, 'days': days, 'previous_active_until': previous_until.isoformat() if previous_until else None, 'active_until': hotel.active_until.isoformat()})
        return payment, hotel


def _recalculate_access_until(hotel):
    """Rebuild entitlement chronology from the immutable initial grant and valid payments."""
    cursor = hotel.initial_access_until
    payments = HotelSubscriptionPayment.objects.select_for_update().filter(
        hotel=hotel, status=HotelSubscriptionPayment.Status.RECORDED,
    ).order_by('paid_at', 'id')
    for payment in payments:
        paid_on = timezone.localtime(payment.paid_at).date()
        start = max(paid_on, cursor + timedelta(days=1)) if cursor else paid_on
        end = start + timedelta(days=payment.duration_days - 1)
        payment.access_start_on = start
        payment.access_end_on = end
        payment.save(update_fields=('access_start_on', 'access_end_on'))
        cursor = end
    hotel.active_until = cursor
    hotel.save(update_fields=('active_until',))
    return hotel


def void_subscription_payment(*, hotel_id, payment_id, actor, reason):
    reason = _require_reason(reason)
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        payment = HotelSubscriptionPayment.objects.select_for_update().get(pk=payment_id, hotel=hotel)
        if payment.status == HotelSubscriptionPayment.Status.VOIDED:
            raise HotelLifecycleError('Pembayaran ini sudah di-void.')
        payment.status = HotelSubscriptionPayment.Status.VOIDED
        payment.voided_at = timezone.now()
        payment.voided_by = actor
        payment.void_reason = reason
        payment.full_clean()
        payment.save(update_fields=('status', 'voided_at', 'voided_by', 'void_reason'))
        _recalculate_access_until(hotel)
        _audit(hotel=hotel, actor=actor, action=HotelAccountAudit.Action.SUBSCRIPTION_PAYMENT_VOIDED,
            reason=reason, metadata={'payment_id': payment.id, 'active_until': hotel.active_until.isoformat() if hotel.active_until else None})
        return payment, hotel


def _require_reason(reason):
    reason = (reason or '').strip()
    if not reason:
        raise HotelLifecycleError('Alasan tindakan wajib diisi.')
    return reason


def _audit(*, hotel, actor, action, reason='', metadata=None):
    return HotelAccountAudit.objects.create(
        hotel=hotel,
        actor=actor,
        action=action,
        reason=reason,
        metadata=metadata or {},
    )


def suspend_hotel(*, hotel_id, actor=None, reason):
    reason = _require_reason(reason)
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        if hotel.account_status == Hotel.AccountStatus.ARCHIVED:
            raise HotelLifecycleError('Hotel yang telah diarsipkan tidak dapat ditangguhkan.')
        if hotel.account_status == Hotel.AccountStatus.SUSPENDED:
            raise HotelLifecycleError('Akun hotel sudah ditangguhkan.')
        previous_status = hotel.account_status
        hotel.set_account_status(Hotel.AccountStatus.SUSPENDED, reason=reason)
        hotel.save(update_fields=(
            'account_status', 'is_active', 'suspended_at', 'suspension_reason',
        ))
        _audit(
            hotel=hotel,
            actor=actor,
            action=HotelAccountAudit.Action.ACCOUNT_SUSPENDED,
            reason=reason,
            metadata={'previous_status': previous_status},
        )
        return hotel


def activate_hotel(*, hotel_id, actor=None, reason=''):
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        if hotel.account_status == Hotel.AccountStatus.ARCHIVED:
            raise HotelLifecycleError('Hotel yang diarsipkan harus dipulihkan terlebih dahulu.')
        if hotel.account_status == Hotel.AccountStatus.ACTIVE:
            raise HotelLifecycleError('Akun hotel sudah aktif.')
        previous_status = hotel.account_status
        hotel.set_account_status(Hotel.AccountStatus.ACTIVE)
        hotel.save(update_fields=('account_status', 'is_active'))
        _audit(
            hotel=hotel,
            actor=actor,
            action=HotelAccountAudit.Action.ACCOUNT_ACTIVATED,
            reason=(reason or '').strip(),
            metadata={'previous_status': previous_status},
        )
        return hotel


def archive_hotel(*, hotel_id, actor=None, reason):
    reason = _require_reason(reason)
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        if hotel.account_status == Hotel.AccountStatus.ARCHIVED:
            raise HotelLifecycleError('Hotel sudah diarsipkan.')
        previous_status = hotel.account_status
        hotel.set_account_status(Hotel.AccountStatus.ARCHIVED, reason=reason)
        hotel.save(update_fields=(
            'account_status', 'is_active', 'archived_at', 'archive_reason',
        ))
        _audit(
            hotel=hotel,
            actor=actor,
            action=HotelAccountAudit.Action.HOTEL_ARCHIVED,
            reason=reason,
            metadata={'previous_status': previous_status},
        )
        return hotel


def restore_archived_hotel(*, hotel_id, actor=None, reason=''):
    """Restore to suspended state so access cannot resume without explicit activation."""
    with transaction.atomic():
        hotel = Hotel.objects.select_for_update().get(pk=hotel_id)
        if hotel.account_status != Hotel.AccountStatus.ARCHIVED:
            raise HotelLifecycleError('Hanya hotel yang diarsipkan yang dapat dipulihkan.')
        hotel.account_status = Hotel.AccountStatus.SUSPENDED
        hotel.is_active = False
        hotel.save(update_fields=('account_status', 'is_active'))
        _audit(
            hotel=hotel,
            actor=actor,
            action=HotelAccountAudit.Action.HOTEL_RESTORED,
            reason=(reason or '').strip(),
            metadata={'restored_to_status': Hotel.AccountStatus.SUSPENDED},
        )
        return hotel
