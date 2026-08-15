from django.db import models
from core.models import Hotel

class RoomCategory(models.Model):
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='room_categories')
    name = models.CharField(max_length=100) # Cth: Deluxe, Suite
    description = models.TextField(blank=True, null=True)
    base_price = models.DecimalField(max_digits=12, decimal_places=2)
    capacity = models.PositiveIntegerField(default=2)

    def __str__(self):
        return f"{self.name} ({self.hotel.name})"

class Room(models.Model):
    STATUS_CHOICES = (
        ('READY', 'Ready (Siap Huni)'),
        ('DIRTY', 'Dirty (Kotor)'),
        ('MAINTENANCE', 'Maintenance (Rusak/Perbaikan)'),
    )

    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='rooms')
    category = models.ForeignKey(RoomCategory, on_delete=models.CASCADE, related_name='rooms')
    room_number = models.CharField(max_length=20)
    operational_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='READY')

    class Meta:
        # Mencegah duplikasi nomor kamar di 1 hotel yang sama
        unique_together = ('hotel', 'room_number')

    def __str__(self):
        return f"Room {self.room_number} - {self.category.name}"