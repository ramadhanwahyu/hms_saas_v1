from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class AdapterCapability(StrEnum):
    INBOUND_WEBHOOK = 'inbound_webhook'
    INBOUND_POLLING = 'inbound_polling'
    OUTBOUND_AVAILABILITY = 'outbound_availability'
    OUTBOUND_RATE = 'outbound_rate'
    OUTBOUND_RESTRICTION = 'outbound_restriction'


class ReservationEventType(StrEnum):
    CREATED = 'RESERVATION_CREATED'
    MODIFIED = 'RESERVATION_MODIFIED'
    CANCELED = 'RESERVATION_CANCELED'


@dataclass(frozen=True)
class NormalizedGuest:
    first_name: str
    last_name: str = ''
    phone: str = ''
    email: str = ''


@dataclass(frozen=True)
class NormalizedReservationItem:
    external_item_id: str
    external_room_type_id: str
    price_per_night: Decimal
    guest_name: str = ''
    external_rate_plan_id: str = ''

    def __post_init__(self):
        if not self.external_item_id or not self.external_room_type_id:
            raise ValueError('External item dan room type ID wajib diisi.')
        if self.price_per_night < 0:
            raise ValueError('Harga per malam tidak boleh negatif.')


@dataclass(frozen=True)
class NormalizedReservationEvent:
    idempotency_key: str
    external_reservation_id: str
    event_type: ReservationEventType
    remote_status: str
    remote_revision: str = ''
    external_event_id: str = ''
    occurred_at: datetime | None = None
    check_in_date: date | None = None
    check_out_date: date | None = None
    guest: NormalizedGuest | None = None
    items: tuple[NormalizedReservationItem, ...] = field(default_factory=tuple)
    total_amount: Decimal | None = None
    currency: str = 'IDR'
    upstream_channel: str = ''

    def __post_init__(self):
        if not self.idempotency_key or not self.external_reservation_id:
            raise ValueError('Idempotency key dan external reservation ID wajib diisi.')
        if self.check_in_date and self.check_out_date and self.check_out_date <= self.check_in_date:
            raise ValueError('Tanggal check-out harus setelah check-in.')
        if self.total_amount is not None and self.total_amount < 0:
            raise ValueError('Total reservasi tidak boleh negatif.')


@dataclass(frozen=True)
class NormalizedAvailability:
    external_room_type_id: str
    date: date
    available_units: int

    def __post_init__(self):
        if not self.external_room_type_id:
            raise ValueError('External room type ID wajib diisi.')
        if self.available_units < 0:
            raise ValueError('Availability tidak boleh negatif.')


@dataclass(frozen=True)
class AdapterPushResult:
    success: bool
    retryable: bool = False
    remote_request_id: str = ''
    message: str = ''
