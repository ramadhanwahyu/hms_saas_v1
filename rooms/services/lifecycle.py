from django.db import transaction
from django.db.models.deletion import ProtectedError

from bookings.models import BookingItem
from rooms.models import Room, RoomCategory, RoomChangeHistory


class RoomLifecycleError(ValueError):
    """Raised when a room lifecycle command would break booking history or inventory."""


ACTIVE_ASSIGNMENT_STATUSES = ('PENDING', 'CONFIRMED', 'CHECKED_IN')


def active_room_assignments(room):
    return BookingItem.objects.filter(
        booking__hotel=room.hotel,
        booking__status__in=ACTIVE_ASSIGNMENT_STATUSES,
        room=room,
    ).select_related('booking')


def room_has_booking_history(room):
    return BookingItem.objects.filter(booking__hotel=room.hotel, room=room).exists()


def room_has_any_history(room):
    return room_has_booking_history(room) or room.change_history.exists()


def _require_no_active_assignments(room):
    assignments = active_room_assignments(room)
    if assignments.exists():
        references = ', '.join(
            assignments.order_by('booking__check_in_date', 'booking_id')
            .values_list('booking__booking_reference', flat=True)[:5]
        )
        raise RoomLifecycleError(
            f'Kamar masih digunakan booking aktif atau mendatang: {references}. '
            'Pindahkan atau batalkan booking tersebut terlebih dahulu.'
        )


def _require_manager(actor, hotel):
    employee = getattr(actor, 'employee', None)
    if employee is None or employee.hotel_id != hotel.id or not employee.is_manager():
        raise RoomLifecycleError('Perubahan kamar hanya dapat dilakukan manager hotel ini.')


def _snapshot(room):
    return {
        'room_number': room.room_number,
        'category': room.category.name,
        'operational_status': room.operational_status,
        'lifecycle_status': room.lifecycle_status,
    }


def _record_change(*, room, actor, action, previous, reason=''):
    current = _snapshot(room)
    RoomChangeHistory.objects.create(
        hotel=room.hotel,
        room=room,
        actor=actor,
        action=action,
        previous_room_number=previous['room_number'],
        current_room_number=current['room_number'],
        previous_category=previous['category'],
        current_category=current['category'],
        previous_operational_status=previous['operational_status'],
        current_operational_status=current['operational_status'],
        previous_lifecycle_status=previous['lifecycle_status'],
        current_lifecycle_status=current['lifecycle_status'],
        reason=(reason or '').strip(),
    )


def update_room_configuration(
    *, hotel, room_id, room_number, category_id, operational_status, actor, reason
):
    room_number = (room_number or '').strip()
    reason = (reason or '').strip()
    valid_statuses = {value for value, _ in Room.STATUS_CHOICES}
    if not room_number:
        raise RoomLifecycleError('Nomor kamar wajib diisi.')
    if operational_status not in valid_statuses:
        raise RoomLifecycleError('Status operasional kamar tidak valid.')

    _require_manager(actor, hotel)
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id, hotel=hotel)
        previous = _snapshot(room)
        if room.lifecycle_status == Room.LifecycleStatus.RETIRED:
            raise RoomLifecycleError('Kamar yang diarsipkan harus dipulihkan sebelum diedit.')
        category = RoomCategory.objects.get(pk=category_id, hotel=hotel)
        changed = (
            room_number != room.room_number
            or category.id != room.category_id
            or operational_status != room.operational_status
        )
        if changed and not reason:
            raise RoomLifecycleError('Alasan perubahan kamar wajib diisi.')
        if (
            category.id != room.category_id
            or (
                operational_status != 'READY'
                and operational_status != room.operational_status
            )
        ):
            _require_no_active_assignments(room)
        if Room.objects.filter(
            hotel=hotel, room_number=room_number
        ).exclude(pk=room.id).exists():
            raise RoomLifecycleError(f'Kamar nomor {room_number} sudah dipakai.')
        room.room_number = room_number
        room.category = category
        room.operational_status = operational_status
        room.save(update_fields=('room_number', 'category', 'operational_status'))
        if previous != _snapshot(room):
            _record_change(
                room=room,
                actor=actor,
                action=RoomChangeHistory.Action.UPDATED,
                previous=previous,
                reason=reason,
            )
        return room


def retire_room(*, hotel, room_id, actor, reason):
    reason = (reason or '').strip()
    if not reason:
        raise RoomLifecycleError('Alasan pengarsipan kamar wajib diisi.')
    _require_manager(actor, hotel)
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id, hotel=hotel)
        if room.lifecycle_status == Room.LifecycleStatus.RETIRED:
            raise RoomLifecycleError('Kamar sudah diarsipkan.')
        previous = _snapshot(room)
        _require_no_active_assignments(room)
        room.retire(actor=actor, reason=reason)
        room.save(update_fields=(
            'lifecycle_status',
            'operational_status',
            'retired_at',
            'retired_by',
            'retirement_reason',
        ))
        _record_change(
            room=room,
            actor=actor,
            action=RoomChangeHistory.Action.RETIRED,
            previous=previous,
            reason=reason,
        )
        return room


def restore_room(*, hotel, room_id, actor):
    _require_manager(actor, hotel)
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id, hotel=hotel)
        if room.lifecycle_status != Room.LifecycleStatus.RETIRED:
            raise RoomLifecycleError('Hanya kamar yang diarsipkan yang dapat dipulihkan.')
        previous = _snapshot(room)
        room.restore()
        room.save(update_fields=(
            'lifecycle_status',
            'operational_status',
            'retired_at',
            'retired_by',
            'retirement_reason',
        ))
        _record_change(
            room=room,
            actor=actor,
            action=RoomChangeHistory.Action.RESTORED,
            previous=previous,
            reason='Kamar dipulihkan untuk pemeriksaan sebelum siap dijual.',
        )
        return room


def delete_unused_room(*, hotel, room_id):
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id, hotel=hotel)
        if room_has_any_history(room):
            raise RoomLifecycleError(
                'Kamar yang memiliki histori tidak dapat dihapus. Arsipkan kamar ini.'
            )
        room_number = room.room_number
        try:
            room.delete()
        except ProtectedError as exc:
            raise RoomLifecycleError(
                'Kamar masih terhubung dengan histori dan tidak dapat dihapus. Arsipkan kamar ini.'
            ) from exc
        return room_number
