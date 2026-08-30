from django.contrib import admin

from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    ExternalReservation,
    ExternalReservationItem,
    InboundEvent,
    IntegrationAuditLog,
    OutboundSyncJob,
)


class DistributionRoomTypeMappingInline(admin.TabularInline):
    model = DistributionRoomTypeMapping
    extra = 0
    fields = (
        'room_category',
        'external_room_type_id',
        'external_name',
        'is_active',
    )


@admin.register(DistributionConnection)
class DistributionConnectionAdmin(admin.ModelAdmin):
    list_display = (
        'display_name',
        'hotel',
        'provider_code',
        'provider_type',
        'external_property_id',
        'environment',
        'is_active',
        'last_successful_sync_at',
    )
    list_filter = ('provider_type', 'environment', 'is_active', 'provider_code', 'hotel')
    search_fields = (
        'display_name',
        'provider_code',
        'external_property_id',
        'hotel__name',
    )
    readonly_fields = ('last_successful_sync_at', 'created_at', 'updated_at')
    inlines = (DistributionRoomTypeMappingInline,)


@admin.register(DistributionRoomTypeMapping)
class DistributionRoomTypeMappingAdmin(admin.ModelAdmin):
    list_display = (
        'connection',
        'room_category',
        'external_room_type_id',
        'external_name',
        'is_active',
    )
    list_filter = ('is_active', 'connection__provider_code', 'connection__hotel')
    search_fields = (
        'external_room_type_id',
        'external_name',
        'room_category__name',
        'connection__hotel__name',
    )


class ImmutableIntegrationRecordAdmin(admin.ModelAdmin):
    """Integration history is produced by services, not manually in admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ExternalReservationItemInline(admin.TabularInline):
    model = ExternalReservationItem
    extra = 0
    can_delete = False
    readonly_fields = (
        'booking_item',
        'external_item_id',
        'external_room_type_id',
        'external_rate_plan_id',
        'created_at',
        'updated_at',
    )

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(ExternalReservation)
class ExternalReservationAdmin(ImmutableIntegrationRecordAdmin):
    list_display = (
        'external_reservation_id',
        'connection',
        'booking',
        'remote_status',
        'remote_revision',
        'sync_state',
        'last_applied_at',
    )
    list_filter = ('sync_state', 'remote_status', 'connection__provider_code')
    search_fields = (
        'external_reservation_id',
        'booking__booking_reference',
        'connection__hotel__name',
    )
    inlines = (ExternalReservationItemInline,)


@admin.register(InboundEvent)
class InboundEventAdmin(ImmutableIntegrationRecordAdmin):
    list_display = (
        'idempotency_key',
        'connection',
        'event_type',
        'external_reservation_id',
        'status',
        'attempt_count',
        'received_at',
    )
    list_filter = ('status', 'event_type', 'connection__provider_code')
    search_fields = (
        'idempotency_key',
        'external_event_id',
        'external_reservation_id',
    )


@admin.register(OutboundSyncJob)
class OutboundSyncJobAdmin(ImmutableIntegrationRecordAdmin):
    list_display = (
        'idempotency_key',
        'connection',
        'topic',
        'room_category',
        'date_from',
        'date_to',
        'status',
        'attempt_count',
        'remote_request_id',
    )
    list_filter = ('status', 'topic', 'connection__provider_code')
    search_fields = ('idempotency_key', 'connection__hotel__name')


@admin.register(IntegrationAuditLog)
class IntegrationAuditLogAdmin(ImmutableIntegrationRecordAdmin):
    list_display = ('created_at', 'hotel', 'connection', 'actor', 'action', 'summary')
    list_filter = ('action', 'hotel')
    search_fields = ('summary', 'target_id', 'connection__display_name')
