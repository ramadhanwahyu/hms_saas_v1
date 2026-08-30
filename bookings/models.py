from django.db import models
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

class BookingItem(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='items')
    room_category = models.ForeignKey(RoomCategory, on_delete=models.PROTECT)
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True)
    price_per_night = models.DecimalField(max_digits=12, decimal_places=2)
    guest_name = models.CharField(max_length=100, blank=True, null=True, help_text="Isi jika nama tamu berbeda dengan pemesan utama")

    def __str__(self):
        return f"{self.booking.booking_reference} - {self.room_category.name}"

class Payment(models.Model):
    PAYMENT_METHOD_CHOICES = (
        ('CASH', 'Tunai'),
        ('TRANSFER', 'Transfer Bank'),
        ('QRIS', 'QRIS'),
        ('OTA', 'OTA Virtual Card'),
        ('FORFEIT', 'Uang Hangus'),
    )
    TYPE_CHOICES = (
        ('DP', 'Down Payment (DP)'),
        ('FULL', 'Pelunasan / Penuh'),
        ('REFUND', 'Refund'),
    )
    
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_date = models.DateTimeField(auto_now_add=True)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default='CASH')
    payment_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='FULL')
    reference_number = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        return f"{self.booking.booking_reference} - {self.amount} ({self.payment_type})"

class BookingAddon(models.Model):
    booking_item = models.ForeignKey(BookingItem, on_delete=models.CASCADE, related_name='addons')
    name = models.CharField(max_length=100) # Contoh: "Extra Bed", "Breakfast"
    price = models.DecimalField(max_digits=12, decimal_places=2) # Harga per pcs per malam
    qty = models.PositiveIntegerField(default=1)

    def __str__(self):
        room_label = (
            self.booking_item.room.room_number
            if self.booking_item.room_id
            else self.booking_item.room_category.name
        )
        return f"{self.name} (x{self.qty}) - {room_label}"
