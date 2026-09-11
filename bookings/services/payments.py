from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q, Sum

from bookings.models import Booking, Payment


class BookingPaymentError(ValueError):
    """Raised when a payment command violates booking financial rules."""


@dataclass(frozen=True)
class BookingPaymentSummary:
    paid_amount: Decimal
    refund_amount: Decimal
    net_paid: Decimal
    balance_due: Decimal


INCOMING_PAYMENT_STATUSES = {'PENDING', 'CONFIRMED', 'CHECKED_IN'}
REFUND_METHODS = {'CASH', 'TRANSFER', 'QRIS', 'OTA'}


def normalize_payment_amount(value):
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BookingPaymentError('Nominal pembayaran tidak valid.') from exc
    if (
        not amount.is_finite()
        or amount.as_tuple().exponent < -2
        or amount.adjusted() > 9
        or amount <= 0
    ):
        raise BookingPaymentError('Nominal pembayaran tidak valid.')
    return amount


def get_booking_payment_summary(booking):
    totals = booking.payments.aggregate(
        paid=Sum('amount', filter=~Q(payment_type='REFUND')),
        refunded=Sum('amount', filter=Q(payment_type='REFUND')),
    )
    paid_amount = totals['paid'] or Decimal('0')
    refund_amount = totals['refunded'] or Decimal('0')
    net_paid = paid_amount - refund_amount
    return BookingPaymentSummary(
        paid_amount=paid_amount,
        refund_amount=refund_amount,
        net_paid=net_paid,
        balance_due=booking.total_amount - net_paid,
    )


def _validate_actor_hotel(actor, hotel):
    employee = getattr(actor, 'employee', None)
    if employee is None or employee.hotel_id != hotel.id:
        raise BookingPaymentError('Aktor transaksi tidak terdaftar pada hotel ini.')


def create_refund_for_locked_booking(*, booking, amount, payment_method, actor, reason):
    """Refund the exact outstanding overpayment while the booking row is locked."""
    amount = normalize_payment_amount(amount)
    reason = (reason or '').strip()
    _validate_actor_hotel(actor, booking.hotel)
    if payment_method not in REFUND_METHODS:
        raise BookingPaymentError('Metode refund tidak valid.')
    if not reason:
        raise BookingPaymentError('Alasan refund wajib diisi.')
    summary = get_booking_payment_summary(booking)
    if summary.balance_due >= 0:
        raise BookingPaymentError(
            'Booking ini tidak memiliki kelebihan pembayaran untuk dikembalikan.'
        )
    refundable_excess = abs(summary.balance_due)
    if amount != refundable_excess:
        raise BookingPaymentError(
            'Nominal refund harus sama dengan seluruh kelebihan pembayaran.'
        )
    if amount > summary.net_paid:
        raise BookingPaymentError(
            'Nominal refund tidak boleh melebihi pembayaran bersih yang diterima.'
        )
    return Payment.objects.create(
        booking=booking,
        amount=amount,
        payment_method=payment_method,
        payment_type='REFUND',
        recorded_by=actor,
        reason=reason,
    )


def record_booking_payment(
    *,
    hotel,
    booking_id,
    amount,
    payment_method,
    payment_type,
    actor,
    reason='',
    reference_number='',
):
    amount = normalize_payment_amount(amount)
    valid_methods = {value for value, _ in Payment.PAYMENT_METHOD_CHOICES}
    valid_types = {value for value, _ in Payment.TYPE_CHOICES}
    if payment_method not in valid_methods or payment_type not in valid_types:
        raise BookingPaymentError('Jenis atau metode pembayaran tidak valid.')
    _validate_actor_hotel(actor, hotel)

    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking_id, hotel=hotel)
        if payment_type == 'REFUND':
            payment = create_refund_for_locked_booking(
                booking=booking,
                amount=amount,
                payment_method=payment_method,
                actor=actor,
                reason=reason,
            )
            return payment, booking

        if booking.status not in INCOMING_PAYMENT_STATUSES:
            raise BookingPaymentError(
                'Pembayaran masuk hanya dapat dicatat pada booking yang masih aktif.'
            )
        summary = get_booking_payment_summary(booking)
        if summary.balance_due <= 0:
            raise BookingPaymentError('Booking ini tidak memiliki sisa tagihan untuk dibayar.')
        if amount > summary.balance_due:
            raise BookingPaymentError(
                'Nominal pembayaran tidak boleh melebihi sisa tagihan.'
            )
        if payment_type == 'FULL' and amount != summary.balance_due:
            raise BookingPaymentError(
                'Pelunasan harus sama dengan seluruh sisa tagihan. Gunakan DP untuk pembayaran sebagian.'
            )

        payment = Payment.objects.create(
            booking=booking,
            amount=amount,
            payment_method=payment_method,
            payment_type=payment_type,
            reference_number=(reference_number or '').strip() or None,
            recorded_by=actor,
            reason=(reason or '').strip(),
        )
        if booking.status == 'PENDING':
            from bookings.services.reservations import apply_booking_status_transition

            apply_booking_status_transition(
                booking,
                'CONFIRMED',
                actor=actor,
                reason='Pembayaran pertama dicatat.',
            )
        return payment, booking
