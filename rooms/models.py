from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models.functions import Lower
from django.utils import timezone
from core.models import Hotel

class RoomCategory(models.Model):
    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='room_categories')
    name = models.CharField(max_length=100) # Cth: Deluxe, Suite
    description = models.TextField(blank=True, null=True)
    base_price = models.DecimalField(max_digits=12, decimal_places=2)
    capacity = models.PositiveIntegerField(default=2)

    def __str__(self):
        return f"{self.name} ({self.hotel.name})"

    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower('name'),
                'hotel',
                name='room_category_name_ci_hotel_uniq',
            ),
            models.CheckConstraint(
                condition=models.Q(base_price__gte=0),
                name='room_category_base_price_nonnegative',
            ),
            models.CheckConstraint(
                condition=models.Q(capacity__gt=0),
                name='room_category_capacity_positive',
            ),
        ]

class Room(models.Model):
    class LifecycleStatus(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Aktif'
        RETIRED = 'RETIRED', 'Diarsipkan'

    STATUS_CHOICES = (
        ('READY', 'Ready (Siap Huni)'),
        ('DIRTY', 'Dirty (Kotor)'),
        ('MAINTENANCE', 'Maintenance (Rusak/Perbaikan)'),
    )

    hotel = models.ForeignKey(Hotel, on_delete=models.CASCADE, related_name='rooms')
    category = models.ForeignKey(RoomCategory, on_delete=models.CASCADE, related_name='rooms')
    room_number = models.CharField(max_length=20)
    operational_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='READY')
    lifecycle_status = models.CharField(
        max_length=20,
        choices=LifecycleStatus.choices,
        default=LifecycleStatus.ACTIVE,
        db_index=True,
    )
    retired_at = models.DateTimeField(null=True, blank=True)
    retired_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='retired_rooms',
    )
    retirement_reason = models.TextField(blank=True)

    class Meta:
        # Mencegah duplikasi nomor kamar di 1 hotel yang sama
        unique_together = ('hotel', 'room_number')
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(lifecycle_status='ACTIVE')
                    | models.Q(
                        lifecycle_status='RETIRED',
                        operational_status='MAINTENANCE',
                    )
                ),
                name='retired_room_requires_maintenance',
            ),
        ]
        indexes = [
            models.Index(
                fields=('hotel', 'lifecycle_status', 'operational_status', 'category'),
                name='room_hotel_inventory_idx',
            ),
        ]

    def __str__(self):
        return f"Room {self.room_number} - {self.category.name}"

    def clean(self):
        super().clean()
        if self.category_id and self.hotel_id and self.category.hotel_id != self.hotel_id:
            raise ValidationError({'category': 'Kategori kamar harus berasal dari hotel yang sama.'})

    def retire(self, *, actor, reason):
        self.lifecycle_status = self.LifecycleStatus.RETIRED
        self.operational_status = 'MAINTENANCE'
        self.retired_at = timezone.now()
        self.retired_by = actor
        self.retirement_reason = reason

    def restore(self):
        self.lifecycle_status = self.LifecycleStatus.ACTIVE
        self.operational_status = 'MAINTENANCE'
        self.retired_at = None
        self.retired_by = None
        self.retirement_reason = ''


class RoomChangeHistory(models.Model):
    class Action(models.TextChoices):
        UPDATED = 'UPDATED', 'Diperbarui'
        RETIRED = 'RETIRED', 'Diarsipkan'
        RESTORED = 'RESTORED', 'Dipulihkan'

    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.PROTECT,
        related_name='room_change_history',
    )
    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        related_name='change_history',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name='room_changes',
    )
    action = models.CharField(max_length=20, choices=Action.choices)
    previous_room_number = models.CharField(max_length=20)
    current_room_number = models.CharField(max_length=20)
    previous_category = models.CharField(max_length=100)
    current_category = models.CharField(max_length=100)
    previous_operational_status = models.CharField(max_length=20)
    current_operational_status = models.CharField(max_length=20)
    previous_lifecycle_status = models.CharField(max_length=20)
    current_lifecycle_status = models.CharField(max_length=20)
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')
        indexes = [
            models.Index(fields=('hotel', 'created_at'), name='room_change_hotel_idx'),
            models.Index(fields=('room', 'created_at'), name='room_change_room_idx'),
        ]

    def clean(self):
        super().clean()
        if self.room_id and self.hotel_id and self.room.hotel_id != self.hotel_id:
            raise ValidationError({'hotel': 'Hotel histori harus sama dengan hotel kamar.'})
