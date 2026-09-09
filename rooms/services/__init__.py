"""Domain services for room inventory and availability."""
from .lifecycle import (
    RoomLifecycleError,
    active_room_assignments,
    delete_unused_room,
    restore_room,
    retire_room,
    room_has_any_history,
    room_has_booking_history,
    update_room_configuration,
)

__all__ = [
    'RoomLifecycleError',
    'active_room_assignments',
    'delete_unused_room',
    'restore_room',
    'retire_room',
    'room_has_any_history',
    'room_has_booking_history',
    'update_room_configuration',
]
