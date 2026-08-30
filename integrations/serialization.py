from integrations.contracts import (
    NormalizedGuest,
    NormalizedReservationEvent,
    NormalizedReservationItem,
    ReservationEventType,
)


def reservation_event_to_payload(event):
    return {
        'idempotency_key': event.idempotency_key,
        'external_event_id': event.external_event_id,
        'external_reservation_id': event.external_reservation_id,
        'event_type': event.event_type.value,
        'remote_status': event.remote_status,
        'remote_revision': event.remote_revision,
        'occurred_at': event.occurred_at.isoformat() if event.occurred_at else None,
        'check_in_date': event.check_in_date.isoformat() if event.check_in_date else None,
        'check_out_date': event.check_out_date.isoformat() if event.check_out_date else None,
        'guest': {
            'first_name': event.guest.first_name,
            'last_name': event.guest.last_name,
            'phone': event.guest.phone,
            'email': event.guest.email,
        } if event.guest else None,
        'items': [
            {
                'external_item_id': item.external_item_id,
                'external_room_type_id': item.external_room_type_id,
                'external_rate_plan_id': item.external_rate_plan_id,
                'price_per_night': str(item.price_per_night),
                'guest_name': item.guest_name,
            }
            for item in event.items
        ],
        'total_amount': str(event.total_amount) if event.total_amount is not None else None,
        'currency': event.currency,
        'upstream_channel': event.upstream_channel,
    }


def reservation_event_from_payload(payload):
    from datetime import date, datetime
    from decimal import Decimal

    guest_payload = payload.get('guest')
    guest = NormalizedGuest(**guest_payload) if guest_payload else None
    items = tuple(
        NormalizedReservationItem(
            external_item_id=item['external_item_id'],
            external_room_type_id=item['external_room_type_id'],
            external_rate_plan_id=item.get('external_rate_plan_id', ''),
            price_per_night=Decimal(str(item['price_per_night'])),
            guest_name=item.get('guest_name', ''),
        )
        for item in payload.get('items', [])
    )
    return NormalizedReservationEvent(
        idempotency_key=payload['idempotency_key'],
        external_event_id=payload.get('external_event_id', ''),
        external_reservation_id=payload['external_reservation_id'],
        event_type=ReservationEventType(payload['event_type']),
        remote_status=payload.get('remote_status', ''),
        remote_revision=payload.get('remote_revision', ''),
        occurred_at=(
            datetime.fromisoformat(payload['occurred_at'])
            if payload.get('occurred_at') else None
        ),
        check_in_date=(
            date.fromisoformat(payload['check_in_date'])
            if payload.get('check_in_date') else None
        ),
        check_out_date=(
            date.fromisoformat(payload['check_out_date'])
            if payload.get('check_out_date') else None
        ),
        guest=guest,
        items=items,
        total_amount=(
            Decimal(str(payload['total_amount']))
            if payload.get('total_amount') is not None else None
        ),
        currency=payload.get('currency', 'IDR'),
        upstream_channel=payload.get('upstream_channel', ''),
    )
