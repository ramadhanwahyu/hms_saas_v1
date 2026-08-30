from django.db.models.signals import post_save, pre_delete, pre_save
from django.dispatch import receiver

from bookings.models import Booking, BookingItem
from integrations.models import DistributionConnection, DistributionRoomTypeMapping
from integrations.services.outbound import (
    enqueue_availability_sync,
    enqueue_category_horizon,
)
from rooms.models import Room


INVENTORY_CONSUMING_STATUSES = {'PENDING', 'CONFIRMED', 'CHECKED_IN'}


def _enqueue_booking_categories(booking, category_ids, date_from, date_to):
    if not category_ids or not date_from or not date_to or date_to <= date_from:
        return
    categories = booking.hotel.room_categories.filter(id__in=category_ids)
    for category in categories:
        enqueue_availability_sync(
            hotel=booking.hotel,
            room_category=category,
            date_from=date_from,
            date_to=date_to,
        )


@receiver(pre_save, sender=Booking, dispatch_uid='integrations_booking_before_save')
def remember_booking_inventory_state(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        instance._inventory_previous_state = None
        return
    instance._inventory_previous_state = sender.objects.filter(pk=instance.pk).values(
        'status',
        'check_in_date',
        'check_out_date',
    ).first()


@receiver(post_save, sender=Booking, dispatch_uid='integrations_booking_after_save')
def enqueue_booking_state_change(sender, instance, created, raw=False, **kwargs):
    if raw or created:
        return
    previous = getattr(instance, '_inventory_previous_state', None)
    if not previous:
        return
    old_consumes = previous['status'] in INVENTORY_CONSUMING_STATUSES
    new_consumes = instance.status in INVENTORY_CONSUMING_STATUSES
    dates_changed = (
        previous['check_in_date'] != instance.check_in_date
        or previous['check_out_date'] != instance.check_out_date
    )
    if old_consumes == new_consumes and not dates_changed:
        return
    category_ids = set(instance.items.values_list('room_category_id', flat=True))
    if old_consumes:
        _enqueue_booking_categories(
            instance,
            category_ids,
            previous['check_in_date'],
            previous['check_out_date'],
        )
    if new_consumes:
        _enqueue_booking_categories(
            instance,
            category_ids,
            instance.check_in_date,
            instance.check_out_date,
        )


@receiver(pre_save, sender=BookingItem, dispatch_uid='integrations_booking_item_before_save')
def remember_booking_item_inventory_state(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        instance._inventory_previous_state = None
        return
    instance._inventory_previous_state = sender.objects.filter(pk=instance.pk).values(
        'booking__hotel_id',
        'booking__status',
        'booking__check_in_date',
        'booking__check_out_date',
        'room_category_id',
    ).first()


@receiver(post_save, sender=BookingItem, dispatch_uid='integrations_booking_item_after_save')
def enqueue_booking_item_change(sender, instance, raw=False, **kwargs):
    if raw:
        return
    previous = getattr(instance, '_inventory_previous_state', None)
    if previous and previous['booking__status'] in INVENTORY_CONSUMING_STATUSES:
        _enqueue_booking_categories(
            instance.booking,
            {previous['room_category_id']},
            previous['booking__check_in_date'],
            previous['booking__check_out_date'],
        )
    if instance.booking.status in INVENTORY_CONSUMING_STATUSES:
        _enqueue_booking_categories(
            instance.booking,
            {instance.room_category_id},
            instance.booking.check_in_date,
            instance.booking.check_out_date,
        )


@receiver(pre_delete, sender=BookingItem, dispatch_uid='integrations_booking_item_deleted')
def enqueue_booking_item_delete(sender, instance, **kwargs):
    if instance.booking.status in INVENTORY_CONSUMING_STATUSES:
        _enqueue_booking_categories(
            instance.booking,
            {instance.room_category_id},
            instance.booking.check_in_date,
            instance.booking.check_out_date,
        )


@receiver(pre_save, sender=Room, dispatch_uid='integrations_room_before_save')
def remember_room_inventory_state(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        instance._inventory_previous_state = None
        return
    instance._inventory_previous_state = sender.objects.filter(pk=instance.pk).values(
        'hotel_id',
        'category_id',
        'operational_status',
    ).first()


@receiver(post_save, sender=Room, dispatch_uid='integrations_room_after_save')
def enqueue_room_change(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    previous = getattr(instance, '_inventory_previous_state', None)
    changed_inventory = created or (
        previous
        and (
            previous['category_id'] != instance.category_id
            or previous['operational_status'] != instance.operational_status
        )
    )
    if not changed_inventory:
        return
    if previous and previous['operational_status'] == 'READY':
        old_category = instance.hotel.room_categories.filter(
            id=previous['category_id']
        ).first()
        if old_category:
            enqueue_category_horizon(hotel=instance.hotel, room_category=old_category)
    if instance.operational_status == 'READY':
        enqueue_category_horizon(hotel=instance.hotel, room_category=instance.category)


@receiver(pre_delete, sender=Room, dispatch_uid='integrations_room_deleted')
def enqueue_room_delete(sender, instance, **kwargs):
    if instance.operational_status == 'READY':
        enqueue_category_horizon(hotel=instance.hotel, room_category=instance.category)


@receiver(
    post_save,
    sender=DistributionRoomTypeMapping,
    dispatch_uid='integrations_mapping_after_save',
)
def enqueue_mapping_activation(sender, instance, raw=False, **kwargs):
    if raw or not instance.is_active or not instance.connection.is_active:
        return
    enqueue_category_horizon(
        hotel=instance.connection.hotel,
        room_category=instance.room_category,
    )


@receiver(
    pre_save,
    sender=DistributionConnection,
    dispatch_uid='integrations_connection_before_save',
)
def remember_connection_state(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        instance._was_active = False
        return
    instance._was_active = sender.objects.filter(pk=instance.pk).values_list(
        'is_active', flat=True
    ).first()


@receiver(
    post_save,
    sender=DistributionConnection,
    dispatch_uid='integrations_connection_after_save',
)
def enqueue_connection_activation(sender, instance, raw=False, **kwargs):
    if raw or not instance.is_active or getattr(instance, '_was_active', False):
        return
    for mapping in instance.room_type_mappings.filter(is_active=True).select_related(
        'room_category'
    ):
        enqueue_category_horizon(
            hotel=instance.hotel,
            room_category=mapping.room_category,
        )
