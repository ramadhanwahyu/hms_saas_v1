from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from core.models import Hotel
from rooms.models import RoomCategory, Room

class Guest(models.Model):
    IDENTITY_CHOICES = (
        ('KTP', 'KTP'),
        ('PASPOR', 'Paspor'),
        ('SIM', 'SIM'),
    )
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='guests')
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True, null=True)
    phone = models.CharField(max_length=20)
    email = models.EmailField(blank=True, null=True)
    identity_type = models.CharField(max_length=20, choices=IDENTITY_CHOICES, default='KTP')
    identity_number = models.CharField(max_length=50, blank=True, null=True)

    def __str__(self):
        return f"{self.first_name} {self.last_name or ''}".strip()

    class Meta:
        indexes = [
            models.Index(fields=('hotel', 'phone'), name='guest_hotel_phone_idx'),
            models.Index(fields=('hotel', 'first_name'), name='guest_hotel_name_idx'),
        ]

class Booking(models.Model):
    STATUS_CHOICES = (
        ('PENDING', 'Pending (Menunggu Pembayaran)'),
        ('CONFIRMED', 'Confirmed (Sudah Bayar/DP)'),
        ('CHECKED_IN', 'Checked-In'),
        ('CHECKED_OUT', 'Checked-Out'),
        ('CANCELED', 'Canceled'),
    )
    
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='bookings')
    guest = models.ForeignKey(Guest, on_delete=models.PROTECT, related_name='bookings')
    booking_reference = models.CharField(max_length=50, unique=True)
    check_in_date = models.DateField()
    check_out_date = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    
    # Fondasi OTA
    source = models.CharField(max_length=50, default='Walk-in') # Cth: Walk-in, Traveloka, Agoda
    external_id = models.CharField(max_length=100, blank=True, null=True)
    
    notes = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.booking_reference} - {self.guest.first_name}"

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(check_out_date__gt=models.F('check_in_date')),
                name='booking_checkout_after_checkin',
            ),
            models.CheckConstraint(
                condition=models.Q(total_amount__gte=0),
                name='booking_total_nonnegative',
            ),
        ]
        indexes = [
            models.Index(
                fields=('hotel', 'status', 'check_in_date', 'check_out_date'),
                name='booking_hotel_status_stay_idx',
            ),
            models.Index(
                fields=('hotel', 'created_at'),
                name='booking_hotel_created_idx',
            ),
        ]

    def clean(self):
        super().clean()
        if self.guest_id and self.hotel_id and self.guest.hotel_id != self.hotel_id:
            raise ValidationError({'guest': 'Tamu harus berasal dari hotel yang sama.'})

class BookingItem(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name='items')
    room_category = models.ForeignKey(RoomCategory, on_delete=models.PROTECT)
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True)
    price_per_night = models.DecimalField(max_digits=12, decimal_places=2)
    guest_name = models.CharField(max_length=100, blank=True, null=True, help_text="Isi jika nama tamu berbeda dengan pemesan utama")

    def __str__(self):
        return f"{self.booking.booking_reference} - {self.room_category.name}"

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price_per_night__gt=0),
                name='booking_item_price_positive',
            ),
        ]

    def clean(self):
        super().clean()
        if not self.booking_id:
            return
        hotel_id = self.booking.hotel_id
        errors = {}
        if self.room_category_id and self.room_category.hotel_id != hotel_id:
            errors['room_category'] = 'Kategori kamar harus berasal dari hotel booking.'
        if self.room_id and self.room.hotel_id != hotel_id:
            errors['room'] = 'Kamar harus berasal dari hotel booking.'
        if self.room_id and self.room.category_id != self.room_category_id:
            errors['room'] = 'Kamar harus sesuai dengan kategori snapshot booking.'
        if errors:
            raise ValidationError(errors)

class Payment(models.Model):
    PAYMENT_METHOD_CHOICES = (
        ('CASH', 'Tunai'),
        ('TRANSFER', 'Transfer Bank'),
        ('QRIS', 'QRIS'),
        ('OTA', 'OTA Virtual Card'),
    )
    TYPE_CHOICES = (
        ('DP', 'Down Payment (DP)'),
        ('FULL', 'Pelunasan / Penuh'),
        ('REFUND', 'Refund'),
    )
    
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name='payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_date = models.DateTimeField(auto_now_add=True)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default='CASH')
    payment_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='FULL')
    reference_number = models.CharField(max_length=100, blank=True, null=True)
    reason = models.TextField(blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='recorded_booking_payments',
    )

    def __str__(self):
        return f"{self.booking.booking_reference} - {self.amount} ({self.payment_type})"

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='booking_payment_amount_positive',
            ),
        ]
        indexes = [
            models.Index(
                fields=('booking', 'payment_date'),
                name='booking_payment_timeline_idx',
            ),
        ]


class BookingCheckoutException(models.Model):
    booking = models.OneToOneField(
        Booking,
        on_delete=models.PROTECT,
        related_name='checkout_exception',
    )
    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.PROTECT,
        related_name='booking_checkout_exceptions',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name='approved_booking_checkout_exceptions',
    )
    outstanding_amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.TextField()
    approved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-approved_at', '-id')
        indexes = [
            models.Index(
                fields=('hotel', 'approved_at'),
                name='checkout_exception_hotel_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(outstanding_amount__gt=0),
                name='checkout_exception_amount_positive',
            ),
        ]

    def clean(self):
        super().clean()
        if self.booking_id and self.hotel_id and self.booking.hotel_id != self.hotel_id:
            raise ValidationError({'hotel': 'Hotel audit harus sama dengan hotel booking.'})

    def __str__(self):
        return f'{self.booking.booking_reference} - Rp {self.outstanding_amount}'


class BookingStatusHistory(models.Model):
    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name='status_history',
    )
    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.PROTECT,
        related_name='booking_status_history',
    )
    from_status = models.CharField(max_length=20, choices=Booking.STATUS_CHOICES)
    to_status = models.CharField(max_length=20, choices=Booking.STATUS_CHOICES)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name='booking_status_changes',
    )
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')
        indexes = [
            models.Index(
                fields=('hotel', 'created_at'),
                name='booking_status_hotel_idx',
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(from_status=models.F('to_status')),
                name='booking_status_must_change',
            ),
        ]

    def clean(self):
        super().clean()
        if self.booking_id and self.hotel_id and self.booking.hotel_id != self.hotel_id:
            raise ValidationError({'hotel': 'Hotel histori harus sama dengan hotel booking.'})

class BookingAddon(models.Model):
    booking_item = models.ForeignKey(BookingItem, on_delete=models.CASCADE, related_name='addons')
    name = models.CharField(max_length=100) # Contoh: "Extra Bed", "Breakfast"
    price = models.DecimalField(max_digits=12, decimal_places=2) # Harga per pcs per malam
    qty = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gte=0),
                name='booking_addon_price_nonnegative',
            ),
            models.CheckConstraint(
                condition=models.Q(qty__gt=0),
                name='booking_addon_qty_positive',
            ),
        ]

    def __str__(self):
        room_label = (
            self.booking_item.room.room_number
            if self.booking_item.room_id
            else self.booking_item.room_category.name
        )
        return f"{self.name} (x{self.qty}) - {room_label}"
