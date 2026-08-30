from dataclasses import dataclass, field
from decimal import Decimal
import uuid

from django.db import transaction
from django.utils import timezone

from bookings.models import Booking, BookingAddon, BookingItem, Guest
from rooms.models import Room, RoomCategory
from rooms.services.availability import (
    AvailabilityError,
    assert_inventory_available,
    assert_physical_rooms_available,
    validate_stay_dates,
)


class BookingLifecycleError(ValueError):
    """Raised when a booking command violates a domain invariant."""


@dataclass(frozen=True)
class BookingAddonInput:
    name: str
    price: Decimal
    qty: int = 1


@dataclass(frozen=True)
class BookingLineInput:
    room_category: RoomCategory
    price_per_night: Decimal
    room: Room | None = None
    guest_name: str = ''
    addons: tuple[BookingAddonInput, ...] = field(default_factory=tuple)


ALLOWED_STATUS_TRANSITIONS = {
    'PENDING': {'CONFIRMED', 'CANCELED'},
    'CONFIRMED': {'CHECKED_IN', 'CANCELED'},
    'CHECKED_IN': {'CHECKED_OUT'},
    'CHECKED_OUT': set(),
    'CANCELED': set(),
}


def _validate_lines(hotel, lines):
    if not lines:
        raise BookingLifecycleError('Minimal satu kamar harus dipilih.')

    for line in lines:
        if line.room_category.hotel_id != hotel.id:
            raise BookingLifecycleError('Salah satu kategori kamar tidak terdaftar pada hotel ini.')
        if line.room is not None:
            if line.room.hotel_id != hotel.id:
                raise BookingLifecycleError('Salah satu kamar tidak terdaftar pada hotel ini.')
            if line.room.category_id != line.room_category.id:
                raise BookingLifecycleError('Kategori kamar tidak sesuai dengan kamar fisik yang dipilih.')
        if line.price_per_night <= 0:
            raise BookingLifecycleError('Harga kamar harus lebih besar dari nol.')
        for addon in line.addons:
            if not addon.name.strip() or addon.price < 0 or addon.qty < 1:
                raise BookingLifecycleError('Data layanan tambahan tidak valid.')


def _lock_inventory(hotel, lines):
    category_ids = sorted({line.room_category.id for line in lines})
    locked_categories = list(
        RoomCategory.objects.select_for_update().filter(
            hotel=hotel,
            id__in=category_ids,
        ).order_by('id')
    )
    if len(locked_categories) != len(category_ids):
        raise BookingLifecycleError('Salah satu kategori kamar tidak terdaftar pada hotel ini.')

    room_ids = sorted({line.room.id for line in lines if line.room is not None})
    locked_rooms = list(
        Room.objects.select_for_update().filter(hotel=hotel, id__in=room_ids).select_related('category')
    )
    if len(locked_rooms) != len(room_ids):
        raise BookingLifecycleError('Salah satu kamar tidak terdaftar pada hotel ini.')
    return locked_rooms


def _validate_inventory(
    hotel,
    lines,
    check_in_date,
    check_out_date,
    exclude_booking_id=None,
    allow_overbooking=False,
):
    try:
        validate_stay_dates(check_in_date, check_out_date)
        if not allow_overbooking:
            assert_inventory_available(
                hotel=hotel,
                requested_category_ids=[line.room_category.id for line in lines],
                check_in_date=check_in_date,
                check_out_date=check_out_date,
                exclude_booking_id=exclude_booking_id,
            )
        physical_rooms = [line.room for line in lines if line.room is not None]
        assert_physical_rooms_available(
            hotel=hotel,
            rooms=physical_rooms,
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            exclude_booking_id=exclude_booking_id,
        )
    except AvailabilityError as exc:
        raise BookingLifecycleError(str(exc)) from exc


def _calculate_total(lines, duration_days):
    total = Decimal('0')
    for line in lines:
        total += line.price_per_night * duration_days
        total += sum(
            addon.price * addon.qty * duration_days
            for addon in line.addons
        )
    return total


def _create_booking_items(booking, lines):
    created_items = []
    for line in lines:
        booking_item = BookingItem.objects.create(
            booking=booking,
            room_category=line.room_category,
            room=line.room,
            price_per_night=line.price_per_night,
            guest_name=line.guest_name,
        )
        BookingAddon.objects.bulk_create([
            BookingAddon(
                booking_item=booking_item,
                name=addon.name.strip(),
                price=addon.price,
                qty=addon.qty,
            )
            for addon in line.addons
        ])
        created_items.append(booking_item)
    return tuple(created_items)


def create_booking(
    *,
    hotel,
    first_name,
    phone,
    check_in_date,
    check_out_date,
    lines,
    source='Walk-in',
    external_id=None,
    notes='',
    initial_status='PENDING',
    last_name='',
    email='',
    require_phone=True,
    reuse_guest_by_phone=True,
    allow_overbooking=False,
):
    """Create a complete booking through the canonical domain workflow."""
    first_name = (first_name or '').strip()
    phone = (phone or '').strip()
    lines = tuple(lines)
    if not first_name or (require_phone and not phone):
        raise BookingLifecycleError('Nama pemesan dan nomor HP wajib diisi.')
    if initial_status not in {'PENDING', 'CONFIRMED'}:
        raise BookingLifecycleError('Status awal booking tidak valid.')
    _validate_lines(hotel, lines)

    with transaction.atomic():
        locked_rooms = _lock_inventory(hotel, lines)
        locked_rooms_by_id = {room.id: room for room in locked_rooms}
        locked_lines = tuple(
            BookingLineInput(
                room_category=line.room_category,
                room=locked_rooms_by_id.get(line.room.id) if line.room is not None else None,
                price_per_night=line.price_per_night,
                guest_name=line.guest_name,
                addons=line.addons,
            )
            for line in lines
        )
        _validate_lines(hotel, locked_lines)
        _validate_inventory(
            hotel,
            locked_lines,
            check_in_date,
            check_out_date,
            allow_overbooking=allow_overbooking,
        )

        guest_defaults = {
            'first_name': first_name,
            'last_name': (last_name or '').strip() or None,
            'email': (email or '').strip() or None,
        }
        if phone and reuse_guest_by_phone:
            guest, _ = Guest.objects.get_or_create(
                phone=phone,
                hotel=hotel,
                defaults=guest_defaults,
            )
        else:
            guest = Guest.objects.create(
                hotel=hotel,
                phone=phone,
                **guest_defaults,
            )
        booking = Booking.objects.create(
            hotel=hotel,
            guest=guest,
            booking_reference=f"BKG{timezone.now().strftime('%Y%m%d')}{str(uuid.uuid4())[:8].upper()}",
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            status=initial_status,
            total_amount=Decimal('0'),
            source=source,
            external_id=external_id,
            notes=notes,
        )

        _create_booking_items(booking, locked_lines)

        duration_days = (check_out_date - check_in_date).days
        booking.total_amount = _calculate_total(locked_lines, duration_days)
        booking.save(update_fields=['total_amount'])
        return booking


def replace_booking_details(
    *,
    hotel,
    booking_id,
    check_in_date,
    check_out_date,
    lines,
    first_name=None,
    last_name=None,
    phone=None,
    email=None,
    notes=None,
    allow_overbooking=False,
):
    """Replace a pre-arrival booking snapshot using canonical inventory rules.

    Callers must remove integration references to obsolete BookingItems in the
    same outer transaction before invoking this command.
    """
    lines = tuple(lines)
    _validate_lines(hotel, lines)

    with transaction.atomic():
        booking = Booking.objects.select_for_update().select_related('guest').get(
            id=booking_id,
            hotel=hotel,
        )
        if booking.status not in {'PENDING', 'CONFIRMED'}:
            raise BookingLifecycleError(
                'Detail booking hanya dapat diganti sebelum tamu check-in.'
            )

        locked_rooms = _lock_inventory(hotel, lines)
        locked_rooms_by_id = {room.id: room for room in locked_rooms}
        locked_lines = tuple(
            BookingLineInput(
                room_category=line.room_category,
                room=locked_rooms_by_id.get(line.room.id) if line.room is not None else None,
                price_per_night=line.price_per_night,
                guest_name=line.guest_name,
                addons=line.addons,
            )
            for line in lines
        )
        _validate_lines(hotel, locked_lines)
        _validate_inventory(
            hotel,
            locked_lines,
            check_in_date,
            check_out_date,
            exclude_booking_id=booking.id,
            allow_overbooking=allow_overbooking,
        )

        booking.items.all().delete()
        created_items = _create_booking_items(booking, locked_lines)

        guest = booking.guest
        guest_update_fields = []
        for field_name, value in (
            ('first_name', first_name),
            ('last_name', last_name),
            ('phone', phone),
            ('email', email),
        ):
            if value is not None:
                cleaned_value = value.strip()
                setattr(guest, field_name, cleaned_value or ('' if field_name == 'phone' else None))
                guest_update_fields.append(field_name)
        if guest_update_fields:
            guest.save(update_fields=guest_update_fields)

        duration_days = (check_out_date - check_in_date).days
        booking.check_in_date = check_in_date
        booking.check_out_date = check_out_date
        booking.total_amount = _calculate_total(locked_lines, duration_days)
        if notes is not None:
            booking.notes = notes
        booking_update_fields = ['check_in_date', 'check_out_date', 'total_amount']
        if notes is not None:
            booking_update_fields.append('notes')
        booking.save(update_fields=booking_update_fields)
        return booking, created_items


def reschedule_booking(*, hotel, booking_id, check_in_date, check_out_date, notes=None):
    """Change stay dates atomically and revalidate both pooled and physical inventory."""
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(id=booking_id, hotel=hotel)
        if booking.status not in {'PENDING', 'CONFIRMED', 'CHECKED_IN'}:
            raise BookingLifecycleError('Booking dengan status ini tidak dapat dijadwalkan ulang.')
        if booking.status == 'CHECKED_IN' and check_in_date != booking.check_in_date:
            raise BookingLifecycleError('Tanggal check-in tidak dapat diubah setelah tamu masuk.')

        items = list(
            booking.items.select_related('room', 'room_category').prefetch_related('addons')
        )
        lines = tuple(
            BookingLineInput(
                room_category=item.room_category,
                room=item.room,
                price_per_night=item.price_per_night,
                guest_name=item.guest_name or '',
                addons=tuple(
                    BookingAddonInput(name=addon.name, price=addon.price, qty=addon.qty)
                    for addon in item.addons.all()
                ),
            )
            for item in items
        )
        _validate_lines(hotel, lines)
        _lock_inventory(hotel, lines)
        _validate_inventory(
            hotel,
            lines,
            check_in_date,
            check_out_date,
            exclude_booking_id=booking.id,
        )

        duration_days = (check_out_date - check_in_date).days
        booking.check_in_date = check_in_date
        booking.check_out_date = check_out_date
        booking.total_amount = _calculate_total(lines, duration_days)
        if notes is not None:
            booking.notes = notes
        booking.save(update_fields=['check_in_date', 'check_out_date', 'total_amount', 'notes'])
        return booking


def apply_booking_status_transition(booking, target_status):
    """Validate and persist a status transition for an already locked booking."""
    if booking.status == target_status:
        return booking
    allowed_targets = ALLOWED_STATUS_TRANSITIONS.get(booking.status, set())
    if target_status not in allowed_targets:
        raise BookingLifecycleError(
            f"Perubahan status {booking.status} ke {target_status} tidak diizinkan."
        )
    booking.status = target_status
    booking.save(update_fields=['status'])
    return booking


def transition_booking(*, hotel, booking_id, target_status):
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(id=booking_id, hotel=hotel)
        return apply_booking_status_transition(booking, target_status)


def cancel_booking(*, hotel, booking_id):
    return transition_booking(
        hotel=hotel,
        booking_id=booking_id,
        target_status='CANCELED',
    )
