from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from bookings.models import BookingItem
from rooms.models import Room, RoomCategory


INVENTORY_CONSUMING_STATUSES = (
    'PENDING',
    'CONFIRMED',
    'CHECKED_IN',
)


class AvailabilityError(ValueError):
    """Raised when a stay would exceed the hotel's canonical inventory."""


@dataclass(frozen=True)
class DailyCategoryAvailability:
    date: date
    total_units: int
    reserved_units: int
    available_units: int
    oversold_units: int


def validate_stay_dates(check_in_date, check_out_date):
    if not check_in_date or not check_out_date:
        raise AvailabilityError('Tanggal check-in dan check-out wajib diisi.')
    if check_out_date <= check_in_date:
        raise AvailabilityError('Tanggal check-out harus setelah check-in.')


def inventory_items_for_stay(
    *,
    hotel,
    check_in_date,
    check_out_date,
    category_ids=None,
    exclude_booking_id=None,
):
    """Return booking items that consume inventory in the requested stay range."""
    validate_stay_dates(check_in_date, check_out_date)
    items = BookingItem.objects.filter(
        booking__hotel=hotel,
        booking__status__in=INVENTORY_CONSUMING_STATUSES,
        booking__check_in_date__lt=check_out_date,
        booking__check_out_date__gt=check_in_date,
    )
    if category_ids is not None:
        items = items.filter(room_category_id__in=category_ids)
    if exclude_booking_id is not None:
        items = items.exclude(booking_id=exclude_booking_id)
    return items


def get_category_availability(
    *,
    hotel,
    room_category,
    check_in_date,
    check_out_date,
    exclude_booking_id=None,
):
    """Calculate canonical, category-level availability for each stay date.

    READY rooms are the current sellable inventory. Every inventory-consuming
    BookingItem reduces pooled category inventory, including items whose
    physical room has not been assigned yet.
    """
    validate_stay_dates(check_in_date, check_out_date)
    if room_category.hotel_id != hotel.id:
        raise AvailabilityError('Kategori kamar tidak terdaftar pada hotel ini.')

    total_units = Room.objects.filter(
        hotel=hotel,
        category=room_category,
        lifecycle_status=Room.LifecycleStatus.ACTIVE,
        operational_status='READY',
    ).count()
    items = list(
        inventory_items_for_stay(
            hotel=hotel,
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            category_ids=[room_category.id],
            exclude_booking_id=exclude_booking_id,
        ).select_related('booking')
    )

    result = []
    current_date = check_in_date
    while current_date < check_out_date:
        reserved_units = sum(
            item.booking.check_in_date <= current_date < item.booking.check_out_date
            for item in items
        )
        result.append(DailyCategoryAvailability(
            date=current_date,
            total_units=total_units,
            reserved_units=reserved_units,
            available_units=max(total_units - reserved_units, 0),
            oversold_units=max(reserved_units - total_units, 0),
        ))
        current_date += timedelta(days=1)
    return result


def assert_inventory_available(
    *,
    hotel,
    requested_category_ids,
    check_in_date,
    check_out_date,
    exclude_booking_id=None,
):
    """Validate pooled category inventory for one or more requested units."""
    validate_stay_dates(check_in_date, check_out_date)
    requested_counts = Counter(requested_category_ids)
    categories = RoomCategory.objects.filter(
        hotel=hotel,
        id__in=requested_counts,
    ).in_bulk()
    if len(categories) != len(requested_counts):
        raise AvailabilityError('Salah satu kategori kamar tidak terdaftar pada hotel ini.')

    for category_id, requested_units in requested_counts.items():
        daily_availability = get_category_availability(
            hotel=hotel,
            room_category=categories[category_id],
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            exclude_booking_id=exclude_booking_id,
        )
        unavailable_dates = [
            day.date for day in daily_availability
            if day.available_units < requested_units
        ]
        if unavailable_dates:
            first_date = unavailable_dates[0].strftime('%d-%m-%Y')
            raise AvailabilityError(
                f"Stok kategori '{categories[category_id].name}' tidak cukup pada {first_date}."
            )


def assert_physical_rooms_available(
    *,
    hotel,
    rooms,
    check_in_date,
    check_out_date,
    exclude_booking_id=None,
):
    """Validate tenant, readiness, category consistency, and room overlap."""
    validate_stay_dates(check_in_date, check_out_date)
    room_ids = [room.id for room in rooms]
    if len(room_ids) != len(set(room_ids)):
        raise AvailabilityError('Kamar yang sama tidak boleh dipilih lebih dari sekali.')

    invalid_rooms = [
        room.room_number for room in rooms
        if room.hotel_id != hotel.id or room.category.hotel_id != hotel.id
    ]
    if invalid_rooms:
        raise AvailabilityError('Salah satu kamar tidak terdaftar pada hotel ini.')

    unavailable_rooms = [
        room.room_number for room in rooms
        if (
            room.lifecycle_status != Room.LifecycleStatus.ACTIVE
            or room.operational_status != 'READY'
        )
    ]
    if unavailable_rooms:
        raise AvailabilityError(
            f"Kamar {', '.join(unavailable_rooms)} tidak berstatus siap huni."
        )

    overlapping_room_ids = set(
        inventory_items_for_stay(
            hotel=hotel,
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            exclude_booking_id=exclude_booking_id,
        ).filter(room_id__in=room_ids).values_list('room_id', flat=True)
    )
    if overlapping_room_ids:
        room_numbers = [
            room.room_number for room in rooms if room.id in overlapping_room_ids
        ]
        raise AvailabilityError(
            f"Kamar {', '.join(room_numbers)} sudah dibooking pada tanggal tersebut."
        )
