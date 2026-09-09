from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.services import operational_hotel_filter
from bookings.services import (
    BookingLifecycleError,
    BookingLineInput,
    cancel_booking,
    create_booking,
    replace_booking_details,
)
from integrations.adapters import AdapterNotFoundError, adapter_registry
from integrations.contracts import AdapterCapability, ReservationEventType
from integrations.models import (
    DistributionRoomTypeMapping,
    ExternalReservation,
    ExternalReservationItem,
    InboundEvent,
)
from integrations.serialization import (
    reservation_event_from_payload,
    reservation_event_to_payload,
)
from rooms.services.availability import get_category_availability


class InboundIntegrationError(ValueError):
    pass


class IdempotencyConflictError(InboundIntegrationError):
    pass


class InboundMappingError(InboundIntegrationError):
    pass


@dataclass(frozen=True)
class InboundIngestionResult:
    event: InboundEvent
    created: bool


def ingest_inbound_payload(*, connection, payload, headers=None):
    """Verify, normalize, and durably store an inbound provider payload."""
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise InboundIntegrationError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    if not connection.is_active or not connection.hotel.is_operational_on():
        raise InboundIntegrationError('Koneksi distribusi tidak aktif.')
    headers = headers or {}
    try:
        definition = adapter_registry.get(connection.provider_code)
    except AdapterNotFoundError as exc:
        raise InboundIntegrationError(str(exc)) from exc
    if AdapterCapability.INBOUND_WEBHOOK not in definition.capabilities:
        raise InboundIntegrationError('Adapter tidak mendukung inbound webhook.')

    adapter = definition.factory(connection=connection)
    adapter.verify_request(payload=payload, headers=headers)
    normalized_event = adapter.normalize_event(payload=payload, headers=headers)
    normalized_payload = reservation_event_to_payload(normalized_event)
    payload_checksum = sha256(payload).hexdigest()

    with transaction.atomic():
        existing = InboundEvent.objects.select_for_update().filter(
            connection=connection,
            idempotency_key=normalized_event.idempotency_key,
        ).first()
        if existing:
            if existing.payload_checksum != payload_checksum:
                raise IdempotencyConflictError(
                    'Idempotency key yang sama diterima dengan payload berbeda.'
                )
            return InboundIngestionResult(event=existing, created=False)

        event = InboundEvent.objects.create(
            connection=connection,
            idempotency_key=normalized_event.idempotency_key,
            external_event_id=normalized_event.external_event_id,
            external_reservation_id=normalized_event.external_reservation_id,
            event_type=normalized_event.event_type.value,
            remote_revision=normalized_event.remote_revision,
            occurred_at=normalized_event.occurred_at,
            normalized_payload=normalized_payload,
            payload_checksum=payload_checksum,
        )
        return InboundIngestionResult(event=event, created=True)


def _set_event_result(event, status, message='', next_attempt_at=None):
    event.status = status
    event.last_error = message
    event.processed_at = timezone.now() if status in {
        InboundEvent.Status.PROCESSED,
        InboundEvent.Status.IGNORED,
    } else None
    event.next_attempt_at = next_attempt_at
    event.save()
    return event


def eligible_inbound_events(*, include_blocked=False):
    now = timezone.now()
    query = Q(status=InboundEvent.Status.PENDING) | Q(
        status=InboundEvent.Status.FAILED,
        next_attempt_at__isnull=False,
        next_attempt_at__lte=now,
    )
    if include_blocked:
        query |= Q(status=InboundEvent.Status.BLOCKED)
    return InboundEvent.objects.filter(query).filter(
        operational_hotel_filter(prefix='connection__hotel__')
    ).order_by('received_at')


def requeue_inbound_event(*, connection, event_id):
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise InboundIntegrationError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    """Requeue a failed/blocked event without processing it in the web request."""
    with transaction.atomic():
        event = InboundEvent.objects.select_for_update().get(
            id=event_id,
            connection=connection,
        )
        if event.status not in {
            InboundEvent.Status.FAILED,
            InboundEvent.Status.BLOCKED,
        }:
            raise InboundIntegrationError(
                'Hanya event gagal atau terblokir yang dapat dijadwalkan ulang.'
            )
        event.status = InboundEvent.Status.PENDING
        event.next_attempt_at = None
        event.last_error = ''
        event.processed_at = None
        event.save()
        return event


def _inbound_retry_at(attempt_count):
    max_attempts = getattr(settings, 'DISTRIBUTION_MAX_RETRY_ATTEMPTS', 8)
    if max_attempts < 1 or attempt_count >= max_attempts:
        return None
    delay_seconds = min(60 * (2 ** max(attempt_count - 1, 0)), 60 * 60)
    return timezone.now() + timedelta(seconds=delay_seconds)


def _is_stale_event(event, normalized_event, external_reservation):
    if (
        external_reservation
        and normalized_event.remote_revision
        and external_reservation.remote_revision == normalized_event.remote_revision
    ):
        return True
    if (
        external_reservation
        and normalized_event.occurred_at
        and external_reservation.remote_updated_at
        and normalized_event.occurred_at < external_reservation.remote_updated_at
    ):
        return True

    newer_history = InboundEvent.objects.filter(
        connection=event.connection,
        external_reservation_id=event.external_reservation_id,
        status__in=(InboundEvent.Status.PROCESSED, InboundEvent.Status.IGNORED),
        occurred_at__isnull=False,
    ).exclude(id=event.id)
    if normalized_event.occurred_at:
        return newer_history.filter(occurred_at__gt=normalized_event.occurred_at).exists()
    return False


def _validate_snapshot(normalized_event):
    if not normalized_event.check_in_date or not normalized_event.check_out_date:
        raise InboundMappingError('Reservation snapshot tidak memiliki tanggal menginap lengkap.')
    if not normalized_event.guest or not normalized_event.guest.first_name.strip():
        raise InboundMappingError('Reservation snapshot tidak memiliki nama tamu.')
    if not normalized_event.items:
        raise InboundMappingError('Reservation snapshot tidak memiliki item kamar.')
    external_item_ids = [item.external_item_id for item in normalized_event.items]
    if len(external_item_ids) != len(set(external_item_ids)):
        raise InboundMappingError('External item ID harus unik dalam satu reservation.')
    if normalized_event.currency != 'IDR':
        raise InboundMappingError(
            f"Mata uang '{normalized_event.currency}' belum didukung oleh HMS."
        )


def _resolve_lines(connection, normalized_event, existing_items=None):
    _validate_snapshot(normalized_event)
    external_room_type_ids = {
        item.external_room_type_id for item in normalized_event.items
    }
    mappings = {
        mapping.external_room_type_id: mapping
        for mapping in DistributionRoomTypeMapping.objects.select_related('room_category').filter(
            connection=connection,
            external_room_type_id__in=external_room_type_ids,
            is_active=True,
        )
    }
    missing_ids = sorted(external_room_type_ids - mappings.keys())
    if missing_ids:
        raise InboundMappingError(
            f"Room type eksternal belum dipetakan: {', '.join(missing_ids)}."
        )

    existing_items = existing_items or {}
    lines = []
    for item in normalized_event.items:
        room_category = mappings[item.external_room_type_id].room_category
        previous_item = existing_items.get(item.external_item_id)
        preserved_room = None
        if (
            previous_item
            and previous_item.booking_item.room_id
            and previous_item.booking_item.room_category_id == room_category.id
        ):
            preserved_room = previous_item.booking_item.room
        lines.append(BookingLineInput(
            room_category=room_category,
            room=preserved_room,
            price_per_night=item.price_per_night,
            guest_name=item.guest_name,
        ))
    return tuple(lines)


def _booking_is_oversold(booking):
    category_ids = set(booking.items.values_list('room_category_id', flat=True))
    for category_id in category_ids:
        category = booking.items.filter(
            room_category_id=category_id
        ).select_related('room_category').first().room_category
        availability = get_category_availability(
            hotel=booking.hotel,
            room_category=category,
            check_in_date=booking.check_in_date,
            check_out_date=booking.check_out_date,
        )
        if any(day.oversold_units for day in availability):
            return True
    return False


def _has_amount_mismatch(booking, normalized_event):
    return (
        normalized_event.total_amount is not None
        and booking.total_amount != normalized_event.total_amount
    )


def _update_external_reservation(external_reservation, normalized_event, attention=False):
    external_reservation.remote_revision = normalized_event.remote_revision
    external_reservation.remote_status = normalized_event.remote_status
    if normalized_event.occurred_at is not None:
        external_reservation.remote_updated_at = normalized_event.occurred_at
    external_reservation.last_applied_at = timezone.now()
    external_reservation.upstream_channel = normalized_event.upstream_channel
    external_reservation.sync_state = (
        ExternalReservation.SyncState.REQUIRES_ATTENTION
        if attention else ExternalReservation.SyncState.APPLIED
    )
    external_reservation.save()


def _create_external_items(external_reservation, normalized_items, booking_items):
    if len(normalized_items) != len(booking_items):
        raise InboundIntegrationError(
            'Jumlah item booking lokal tidak sesuai dengan snapshot reservation eksternal.'
        )
    for normalized_item, booking_item in zip(normalized_items, booking_items):
        ExternalReservationItem.objects.create(
            external_reservation=external_reservation,
            booking_item=booking_item,
            external_item_id=normalized_item.external_item_id,
            external_room_type_id=normalized_item.external_room_type_id,
            external_rate_plan_id=normalized_item.external_rate_plan_id,
        )


def _create_external_reservation(event, normalized_event):
    lines = _resolve_lines(event.connection, normalized_event)
    guest = normalized_event.guest
    booking = create_booking(
        hotel=event.connection.hotel,
        first_name=guest.first_name,
        last_name=guest.last_name,
        phone=guest.phone,
        email=guest.email,
        check_in_date=normalized_event.check_in_date,
        check_out_date=normalized_event.check_out_date,
        lines=lines,
        # These legacy Booking fields are display/search mirrors only. The full,
        # authoritative identity remains on ExternalReservation.
        source=event.connection.display_name[:50],
        external_id=normalized_event.external_reservation_id[:100],
        initial_status='CONFIRMED',
        require_phone=False,
        reuse_guest_by_phone=False,
        allow_overbooking=True,
    )
    external_reservation = ExternalReservation.objects.create(
        connection=event.connection,
        booking=booking,
        external_reservation_id=normalized_event.external_reservation_id,
    )
    booking_items = tuple(booking.items.order_by('id'))
    _create_external_items(external_reservation, normalized_event.items, booking_items)
    attention = _booking_is_oversold(booking) or _has_amount_mismatch(
        booking, normalized_event
    )
    _update_external_reservation(external_reservation, normalized_event, attention)
    return external_reservation


def _modify_external_reservation(external_reservation, normalized_event):
    existing_items = {
        item.external_item_id: item
        for item in external_reservation.items.select_related(
            'booking_item__room',
            'booking_item__room_category',
        )
    }
    lines = _resolve_lines(
        external_reservation.connection,
        normalized_event,
        existing_items=existing_items,
    )
    external_reservation.items.all().delete()
    guest = normalized_event.guest
    booking, booking_items = replace_booking_details(
        hotel=external_reservation.connection.hotel,
        booking_id=external_reservation.booking_id,
        check_in_date=normalized_event.check_in_date,
        check_out_date=normalized_event.check_out_date,
        lines=lines,
        first_name=guest.first_name,
        last_name=guest.last_name,
        phone=guest.phone,
        email=guest.email,
        allow_overbooking=True,
    )
    _create_external_items(external_reservation, normalized_event.items, booking_items)
    attention = _booking_is_oversold(booking) or _has_amount_mismatch(
        booking, normalized_event
    )
    _update_external_reservation(external_reservation, normalized_event, attention)
    return external_reservation


def _apply_event(event, normalized_event):
    external_reservation = ExternalReservation.objects.select_for_update().filter(
        connection=event.connection,
        external_reservation_id=normalized_event.external_reservation_id,
    ).select_related('booking').first()

    if _is_stale_event(event, normalized_event, external_reservation):
        return InboundEvent.Status.IGNORED, 'Event lebih lama atau revision sudah diterapkan.'

    if normalized_event.event_type == ReservationEventType.CANCELED:
        if not external_reservation:
            return InboundEvent.Status.PROCESSED, (
                'Cancellation untuk reservation yang belum dikenal disimpan sebagai tombstone.'
            )
        try:
            cancel_booking(
                hotel=event.connection.hotel,
                booking_id=external_reservation.booking_id,
                actor=None,
                reason='Pembatalan diterima dari provider distribusi.',
            )
        except BookingLifecycleError as exc:
            external_reservation.sync_state = ExternalReservation.SyncState.REQUIRES_ATTENTION
            external_reservation.save()
            return InboundEvent.Status.BLOCKED, str(exc)
        _update_external_reservation(external_reservation, normalized_event)
        return InboundEvent.Status.PROCESSED, ''

    if external_reservation:
        _modify_external_reservation(external_reservation, normalized_event)
        return InboundEvent.Status.PROCESSED, ''

    if normalized_event.event_type == ReservationEventType.MODIFIED:
        return InboundEvent.Status.BLOCKED, (
            'Modification diterima sebelum reservation awal; reconciliation diperlukan.'
        )

    _create_external_reservation(event, normalized_event)
    return InboundEvent.Status.PROCESSED, ''


def process_inbound_event(event_id):
    """Apply one durable inbound event to HMS through booking domain services."""
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise InboundIntegrationError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    try:
        with transaction.atomic():
            event = InboundEvent.objects.select_for_update().select_related(
                'connection__hotel'
            ).get(id=event_id)
            if event.status in {InboundEvent.Status.PROCESSED, InboundEvent.Status.IGNORED}:
                return event
            if (
                event.status == InboundEvent.Status.FAILED
                and (
                    event.next_attempt_at is None
                    or event.next_attempt_at > timezone.now()
                )
            ):
                return event
            if not event.connection.is_active or not event.connection.hotel.is_operational_on():
                return _set_event_result(
                    event,
                    InboundEvent.Status.BLOCKED,
                    'Koneksi atau hotel tidak aktif.',
                )

            event.status = InboundEvent.Status.PROCESSING
            event.attempt_count += 1
            event.last_error = ''
            event.save()
            normalized_event = reservation_event_from_payload(event.normalized_payload)
            result_status, message = _apply_event(event, normalized_event)
            return _set_event_result(event, result_status, message)
    except (InboundMappingError, BookingLifecycleError) as exc:
        with transaction.atomic():
            event = InboundEvent.objects.select_for_update().get(id=event_id)
            event.attempt_count += 1
            return _set_event_result(event, InboundEvent.Status.BLOCKED, str(exc))
    except Exception as exc:
        with transaction.atomic():
            event = InboundEvent.objects.select_for_update().get(id=event_id)
            event.attempt_count += 1
            return _set_event_result(
                event,
                InboundEvent.Status.FAILED,
                str(exc),
                next_attempt_at=_inbound_retry_at(event.attempt_count),
            )
