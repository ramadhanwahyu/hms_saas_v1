from dataclasses import dataclass
from datetime import date

from django.utils import timezone
from django.db.models import Q

from core.models import Employee, Hotel


_MONTH_NAMES_ID = (
    '', 'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
    'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember',
)


class HotelAccessDenied(Exception):
    """Raised when a hotel employee has no current operational access."""


@dataclass(frozen=True)
class HotelAccess:
    hotel: Hotel
    access_date: date


def wib_access_date(value=None):
    """Return the subscription access date using the project's Asia/Jakarta zone."""
    if value is None:
        return timezone.localdate()
    if isinstance(value, date) and not hasattr(value, 'hour'):
        return value
    return timezone.localtime(value).date()


def format_wib_access_deadline(access_date):
    if not access_date:
        return ''
    return f'{access_date.day} {_MONTH_NAMES_ID[access_date.month]} {access_date.year}, 23.59 WIB'


def operational_hotel_filter(*, prefix='', access_date=None):
    """Build a queryset predicate for a Hotel relation (for example `connection__hotel__`)."""
    access_date = wib_access_date(access_date)
    return (
        Q(**{f'{prefix}is_active': True})
        & Q(**{f'{prefix}account_status': Hotel.AccountStatus.ACTIVE})
        & (
            Q(**{f'{prefix}active_until__isnull': True})
            | Q(**{f'{prefix}active_until__gte': access_date})
        )
    )


def hotel_access_message(hotel, *, access_date=None):
    """Human-readable denial reason that can be safely shown to hotel users."""
    access_date = wib_access_date(access_date)
    if hotel.account_status == Hotel.AccountStatus.SUSPENDED:
        return 'Akun hotel sedang ditangguhkan. Hubungi administrator platform.'
    if hotel.account_status == Hotel.AccountStatus.ARCHIVED:
        return 'Akun hotel telah diarsipkan dan tidak dapat mengakses operasional.'
    if hotel.active_until and access_date > hotel.active_until:
        deadline = format_wib_access_deadline(hotel.active_until)
        return f'Masa aktif akun hotel berakhir pada {deadline}. Hubungi administrator platform.'
    return 'Akun hotel tidak memiliki akses operasional saat ini.'


def get_operational_hotel_for_user(user, *, access_date=None):
    """Resolve the user's hotel only when its lifecycle grants WIB access."""
    try:
        employee = user.employee
    except Employee.DoesNotExist as exc:
        raise HotelAccessDenied('Akun Anda belum terhubung ke hotel.') from exc

    access_date = wib_access_date(access_date)
    hotel = employee.hotel
    if not hotel.is_operational_on(access_date):
        raise HotelAccessDenied(hotel_access_message(hotel, access_date=access_date))
    return HotelAccess(hotel=hotel, access_date=access_date)
