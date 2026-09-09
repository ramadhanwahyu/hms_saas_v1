import uuid

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.db.models import Q

from bookings.models import Booking, BookingItem
from core.models import Hotel
from rooms.models import RoomCategory


class ValidatedModel(models.Model):
    """Run model and constraint validation on normal ORM saves.

    Database constraints remain the final guard against concurrent writes.
    Bulk operations must perform their own domain validation because Django
    intentionally bypasses ``save()`` for those operations.
    """

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class DistributionConnection(ValidatedModel):
    class ProviderType(models.TextChoices):
        CHANNEL_MANAGER = 'CHANNEL_MANAGER', 'Channel manager'
        OTA_DIRECT = 'OTA_DIRECT', 'OTA langsung'
        OTHER = 'OTHER', 'Sistem distribusi lain'
        FAKE = 'FAKE', 'Fake / Pengujian'

    class Environment(models.TextChoices):
        FAKE = 'FAKE', 'Fake / Test'
        SANDBOX = 'SANDBOX', 'Sandbox'
        PRODUCTION = 'PRODUCTION', 'Production'

    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.CASCADE,
        related_name='distribution_connections',
    )
    webhook_public_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text='Identifier publik opaque untuk endpoint webhook provider.',
    )
    provider_code = models.SlugField(max_length=50)
    provider_type = models.CharField(
        max_length=30,
        choices=ProviderType.choices,
        default=ProviderType.OTHER,
    )
    display_name = models.CharField(max_length=100)
    external_property_id = models.CharField(max_length=150)
    environment = models.CharField(
        max_length=20,
        choices=Environment.choices,
        default=Environment.FAKE,
    )
    is_active = models.BooleanField(default=False)
    last_successful_sync_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('hotel_id', 'provider_code', 'external_property_id')
        verbose_name = 'distribution connection'
        verbose_name_plural = 'distribution connections'
        constraints = [
            models.UniqueConstraint(
                fields=('hotel', 'provider_code', 'external_property_id'),
                name='uniq_channel_connection_property',
            ),
        ]
        indexes = [
            models.Index(fields=('hotel', 'is_active'), name='channel_hotel_active_idx'),
            models.Index(fields=('provider_code', 'is_active'), name='channel_provider_active_idx'),
        ]

    def clean(self):
        self.provider_code = (self.provider_code or '').strip().lower()
        self.external_property_id = (self.external_property_id or '').strip()
        self.display_name = (self.display_name or '').strip()
        if self.is_active and self.hotel_id and not self.hotel.is_operational_on():
            raise ValidationError({'is_active': 'Hotel nonaktif tidak dapat mengaktifkan koneksi.'})
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                'provider_code',
                'external_property_id',
                'webhook_public_id',
            ).first()
            if previous and previous['webhook_public_id'] != self.webhook_public_id:
                raise ValidationError({
                    'webhook_public_id': 'Identifier webhook publik tidak dapat diubah.'
                })
            identity_changed = previous and (
                previous['provider_code'] != self.provider_code
                or previous['external_property_id'] != self.external_property_id
            )
            if identity_changed and (
                self.external_reservations.exists()
                or self.inbound_events.exists()
                or self.outbound_sync_jobs.exists()
            ):
                raise ValidationError(
                    'Provider dan property ID tidak dapat diubah setelah histori sinkronisasi tercatat.'
                )

    def __str__(self):
        return f'{self.hotel.name} - {self.display_name}'


class DistributionRoomTypeMapping(ValidatedModel):
    connection = models.ForeignKey(
        DistributionConnection,
        on_delete=models.CASCADE,
        related_name='room_type_mappings',
    )
    room_category = models.ForeignKey(
        RoomCategory,
        on_delete=models.PROTECT,
        related_name='distribution_room_type_mappings',
    )
    external_room_type_id = models.CharField(max_length=150)
    external_name = models.CharField(max_length=150, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('connection_id', 'room_category__name')
        verbose_name = 'distribution room type mapping'
        verbose_name_plural = 'distribution room type mappings'
        constraints = [
            models.UniqueConstraint(
                fields=('connection', 'external_room_type_id'),
                name='uniq_connection_external_room',
            ),
            models.UniqueConstraint(
                fields=('connection', 'room_category'),
                name='uniq_connection_room_category',
            ),
        ]

    def clean(self):
        self.external_room_type_id = (self.external_room_type_id or '').strip()
        self.external_name = (self.external_name or '').strip()
        if (
            self.connection_id
            and self.room_category_id
            and self.connection.hotel_id != self.room_category.hotel_id
        ):
            raise ValidationError({
                'room_category': 'Kategori kamar harus berasal dari hotel yang sama dengan koneksi.'
            })

    def __str__(self):
        return f'{self.connection} - {self.room_category.name}'


class ExternalReservation(ValidatedModel):
    class SyncState(models.TextChoices):
        APPLIED = 'APPLIED', 'Applied'
        IGNORED = 'IGNORED', 'Ignored'
        REQUIRES_ATTENTION = 'REQUIRES_ATTENTION', 'Requires attention'

    connection = models.ForeignKey(
        DistributionConnection,
        on_delete=models.PROTECT,
        related_name='external_reservations',
    )
    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name='external_reservations',
    )
    external_reservation_id = models.CharField(max_length=150)
    remote_revision = models.CharField(max_length=100, blank=True)
    remote_status = models.CharField(max_length=100, blank=True)
    sync_state = models.CharField(
        max_length=30,
        choices=SyncState.choices,
        default=SyncState.APPLIED,
    )
    upstream_channel = models.CharField(max_length=100, blank=True)
    remote_updated_at = models.DateTimeField(null=True, blank=True)
    last_applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('connection', 'external_reservation_id'),
                name='uniq_connection_reservation',
            ),
            models.UniqueConstraint(
                fields=('connection', 'booking'),
                name='uniq_connection_booking',
            ),
        ]
        indexes = [
            models.Index(
                fields=('connection', 'remote_status'),
                name='external_res_remote_idx',
            ),
            models.Index(
                fields=('connection', 'sync_state'),
                name='external_res_sync_idx',
            ),
        ]

    def clean(self):
        self.external_reservation_id = (self.external_reservation_id or '').strip()
        self.remote_revision = (self.remote_revision or '').strip()
        self.remote_status = (self.remote_status or '').strip()
        self.upstream_channel = (self.upstream_channel or '').strip()
        if (
            self.connection_id
            and self.booking_id
            and self.connection.hotel_id != self.booking.hotel_id
        ):
            raise ValidationError({
                'booking': 'Booking harus berasal dari hotel yang sama dengan koneksi.'
            })

    def __str__(self):
        return f'{self.connection.provider_code}:{self.external_reservation_id}'


class ExternalReservationItem(ValidatedModel):
    external_reservation = models.ForeignKey(
        ExternalReservation,
        on_delete=models.CASCADE,
        related_name='items',
    )
    booking_item = models.ForeignKey(
        BookingItem,
        on_delete=models.PROTECT,
        related_name='external_reservation_items',
    )
    external_item_id = models.CharField(max_length=150)
    external_room_type_id = models.CharField(max_length=150)
    external_rate_plan_id = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('external_reservation_id', 'external_item_id')
        constraints = [
            models.UniqueConstraint(
                fields=('external_reservation', 'external_item_id'),
                name='uniq_external_reservation_item',
            ),
            models.UniqueConstraint(
                fields=('external_reservation', 'booking_item'),
                name='uniq_external_booking_item',
            ),
        ]

    def clean(self):
        self.external_item_id = (self.external_item_id or '').strip()
        self.external_room_type_id = (self.external_room_type_id or '').strip()
        self.external_rate_plan_id = (self.external_rate_plan_id or '').strip()
        if (
            self.external_reservation_id
            and self.booking_item_id
            and self.external_reservation.booking_id != self.booking_item.booking_id
        ):
            raise ValidationError({
                'booking_item': 'Booking item harus menjadi bagian dari booking eksternal yang sama.'
            })

    def __str__(self):
        return f'{self.external_reservation} - {self.external_item_id}'


class InboundEvent(ValidatedModel):
    class EventType(models.TextChoices):
        RESERVATION_CREATED = 'RESERVATION_CREATED', 'Reservation created'
        RESERVATION_MODIFIED = 'RESERVATION_MODIFIED', 'Reservation modified'
        RESERVATION_CANCELED = 'RESERVATION_CANCELED', 'Reservation canceled'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        PROCESSING = 'PROCESSING', 'Processing'
        PROCESSED = 'PROCESSED', 'Processed'
        IGNORED = 'IGNORED', 'Ignored'
        FAILED = 'FAILED', 'Failed'
        BLOCKED = 'BLOCKED', 'Blocked'

    connection = models.ForeignKey(
        DistributionConnection,
        on_delete=models.PROTECT,
        related_name='inbound_events',
    )
    idempotency_key = models.CharField(max_length=255)
    external_event_id = models.CharField(max_length=150, blank=True)
    external_reservation_id = models.CharField(max_length=150, blank=True)
    event_type = models.CharField(max_length=30, choices=EventType.choices)
    remote_revision = models.CharField(max_length=100, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    normalized_payload = models.JSONField(
        default=dict,
        blank=True,
        encoder=DjangoJSONEncoder,
    )
    payload_checksum = models.CharField(max_length=64, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    attempt_count = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('received_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('connection', 'idempotency_key'),
                name='uniq_connection_inbound_event',
            ),
        ]
        indexes = [
            models.Index(fields=('status', 'next_attempt_at'), name='inbound_retry_idx'),
            models.Index(
                fields=('connection', 'external_reservation_id'),
                name='inbound_reservation_idx',
            ),
        ]

    def clean(self):
        self.idempotency_key = (self.idempotency_key or '').strip()
        self.external_event_id = (self.external_event_id or '').strip()
        self.external_reservation_id = (self.external_reservation_id or '').strip()
        self.remote_revision = (self.remote_revision or '').strip()
        self.payload_checksum = (self.payload_checksum or '').strip().lower()
        if not isinstance(self.normalized_payload, dict):
            raise ValidationError({'normalized_payload': 'Normalized payload harus berupa object.'})

    def __str__(self):
        return f'{self.connection.provider_code}:{self.idempotency_key}'


class DistributionWorkerHeartbeat(models.Model):
    """Platform-level liveness record for an external distribution worker."""

    worker_name = models.CharField(max_length=100, unique=True)
    last_seen_at = models.DateTimeField()

    class Meta:
        verbose_name = 'distribution worker heartbeat'
        verbose_name_plural = 'distribution worker heartbeats'

    def __str__(self):
        return f'{self.worker_name} @ {self.last_seen_at}'


class OutboundSyncJob(ValidatedModel):
    class Topic(models.TextChoices):
        AVAILABILITY = 'AVAILABILITY', 'Availability'
        RATE = 'RATE', 'Rate'
        RESTRICTION = 'RESTRICTION', 'Restriction'

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        PROCESSING = 'PROCESSING', 'Processing'
        SUCCEEDED = 'SUCCEEDED', 'Succeeded'
        FAILED = 'FAILED', 'Failed'

    connection = models.ForeignKey(
        DistributionConnection,
        on_delete=models.PROTECT,
        related_name='outbound_sync_jobs',
    )
    topic = models.CharField(
        max_length=20,
        choices=Topic.choices,
        default=Topic.AVAILABILITY,
    )
    room_category = models.ForeignKey(
        RoomCategory,
        on_delete=models.PROTECT,
        related_name='outbound_sync_jobs',
    )
    date_from = models.DateField()
    date_to = models.DateField(
        help_text='Batas akhir eksklusif; tanggal ini tidak ikut disinkronkan.'
    )
    idempotency_key = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    attempt_count = models.PositiveIntegerField(default=0)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    lease_token = models.UUIDField(null=True, blank=True, editable=False)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    remote_request_id = models.CharField(max_length=150, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('created_at',)
        constraints = [
            models.CheckConstraint(
                condition=Q(date_to__gt=models.F('date_from')),
                name='outbound_valid_date_range',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status='PROCESSING',
                        lease_token__isnull=False,
                        processing_started_at__isnull=False,
                    )
                    | Q(
                        ~Q(status='PROCESSING'),
                        lease_token__isnull=True,
                        processing_started_at__isnull=True,
                    )
                ),
                name='outbound_processing_has_lease',
            ),
        ]
        indexes = [
            models.Index(fields=('status', 'next_attempt_at'), name='outbound_retry_idx'),
            models.Index(
                fields=('connection', 'topic', 'room_category'),
                name='outbound_scope_idx',
            ),
        ]

    def clean(self):
        if (
            self.connection_id
            and self.room_category_id
            and self.connection.hotel_id != self.room_category.hotel_id
        ):
            raise ValidationError({
                'room_category': 'Kategori kamar harus berasal dari hotel yang sama dengan koneksi.'
            })
        if self.date_from and self.date_to and self.date_to <= self.date_from:
            raise ValidationError({'date_to': 'Tanggal akhir harus setelah tanggal awal.'})
        if self.status == self.Status.PROCESSING:
            if not self.lease_token or not self.processing_started_at:
                raise ValidationError('Job processing wajib mempunyai lease aktif.')
        elif self.lease_token or self.processing_started_at:
            raise ValidationError('Lease hanya boleh tersimpan pada job processing.')

    def __str__(self):
        return f'{self.connection} - {self.topic} {self.date_from}:{self.date_to}'


class IntegrationAuditLog(ValidatedModel):
    class Action(models.TextChoices):
        CONNECTION_CREATED = 'CONNECTION_CREATED', 'Connection created'
        CONNECTION_UPDATED = 'CONNECTION_UPDATED', 'Connection updated'
        MAPPING_CREATED = 'MAPPING_CREATED', 'Mapping created'
        MAPPING_UPDATED = 'MAPPING_UPDATED', 'Mapping updated'
        INBOUND_REQUEUED = 'INBOUND_REQUEUED', 'Inbound requeued'
        OUTBOUND_REQUEUED = 'OUTBOUND_REQUEUED', 'Outbound requeued'
        RECONCILIATION_ENQUEUED = 'RECONCILIATION_ENQUEUED', 'Reconciliation enqueued'
        FAKE_EVENT_INGESTED = 'FAKE_EVENT_INGESTED', 'Fake event ingested'

    hotel = models.ForeignKey(
        Hotel,
        on_delete=models.CASCADE,
        related_name='integration_audit_logs',
    )
    connection = models.ForeignKey(
        DistributionConnection,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='integration_audit_logs',
    )
    action = models.CharField(max_length=40, choices=Action.choices)
    target_type = models.CharField(max_length=50, blank=True)
    target_id = models.CharField(max_length=100, blank=True)
    summary = models.CharField(max_length=255)
    metadata = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)
        indexes = [
            models.Index(fields=('hotel', 'created_at'), name='int_audit_hotel_idx'),
            models.Index(
                fields=('connection', 'created_at'),
                name='int_audit_connection_idx',
            ),
        ]

    def clean(self):
        self.target_type = (self.target_type or '').strip()
        self.target_id = (self.target_id or '').strip()
        self.summary = (self.summary or '').strip()
        if not isinstance(self.metadata, dict):
            raise ValidationError({'metadata': 'Metadata audit harus berupa object.'})
        if self.connection_id and self.connection.hotel_id != self.hotel_id:
            raise ValidationError({
                'connection': 'Koneksi audit harus berasal dari hotel yang sama.'
            })
        if not self.summary:
            raise ValidationError({'summary': 'Ringkasan audit wajib diisi.'})

    def __str__(self):
        return f'{self.hotel.name} - {self.action} - {self.created_at}'
