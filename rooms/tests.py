from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from bookings.models import Booking, BookingItem, Guest
from core.models import Employee, Hotel
from rooms.models import Room, RoomCategory, RoomChangeHistory
from rooms.services.availability import (
    AvailabilityError,
    assert_inventory_available,
    get_category_availability,
)
from rooms.services.lifecycle import (
    RoomLifecycleError,
    delete_unused_room,
    retire_room,
    restore_room,
    update_room_configuration,
)


class CanonicalAvailabilityTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel A', address='Jakarta', phone='1', email='a@example.com'
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
            capacity=2,
        )
        self.room_101 = Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='101'
        )
        self.room_102 = Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='102'
        )

    def create_item(self, *, status='CONFIRMED', room=None, reference='BOOKING-1'):
        guest = Guest.objects.create(
            hotel=self.hotel, first_name=reference, phone=f'08{Booking.objects.count()}'
        )
        booking = Booking.objects.create(
            hotel=self.hotel,
            guest=guest,
            booking_reference=reference,
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
            status=status,
        )
        return BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=room,
            price_per_night=Decimal('300000'),
        )

    def availability(self):
        return get_category_availability(
            hotel=self.hotel,
            room_category=self.category,
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
        )

    def test_unassigned_booking_item_reduces_pooled_inventory(self):
        self.create_item(room=None)

        availability = self.availability()

        self.assertEqual([day.total_units for day in availability], [2, 2])
        self.assertEqual([day.reserved_units for day in availability], [1, 1])
        self.assertEqual([day.available_units for day in availability], [1, 1])

    def test_canceled_and_checked_out_bookings_do_not_consume_current_inventory(self):
        self.create_item(status='CANCELED', reference='CANCELED')
        self.create_item(status='CHECKED_OUT', reference='CHECKED-OUT')

        self.assertEqual([day.available_units for day in self.availability()], [2, 2])

    def test_availability_is_isolated_by_hotel(self):
        other_hotel = Hotel.objects.create(
            name='Hotel B', address='Bandung', phone='2', email='b@example.com'
        )
        other_category = RoomCategory.objects.create(
            hotel=other_hotel,
            name='Deluxe',
            base_price=Decimal('300000'),
            capacity=2,
        )
        other_room = Room.objects.create(
            hotel=other_hotel, category=other_category, room_number='101'
        )
        other_guest = Guest.objects.create(
            hotel=other_hotel, first_name='Other', phone='0899'
        )
        other_booking = Booking.objects.create(
            hotel=other_hotel,
            guest=other_guest,
            booking_reference='OTHER-HOTEL',
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
            status='CONFIRMED',
        )
        BookingItem.objects.create(
            booking=other_booking,
            room_category=other_category,
            room=other_room,
            price_per_night=Decimal('300000'),
        )

        self.assertEqual([day.available_units for day in self.availability()], [2, 2])

    def test_capacity_validation_counts_assigned_and_unassigned_items(self):
        self.create_item(room=None)

        with self.assertRaises(AvailabilityError):
            assert_inventory_available(
                hotel=self.hotel,
                requested_category_ids=[self.category.id, self.category.id],
                check_in_date=date(2026, 9, 10),
                check_out_date=date(2026, 9, 12),
            )

    def test_maintenance_room_is_not_counted_as_sellable_inventory(self):
        self.room_102.operational_status = 'MAINTENANCE'
        self.room_102.save(update_fields=['operational_status'])

        availability = self.availability()

        self.assertEqual([day.total_units for day in availability], [1, 1])

    def test_retired_room_is_not_counted_as_sellable_inventory(self):
        self.room_102.lifecycle_status = Room.LifecycleStatus.RETIRED
        self.room_102.operational_status = 'MAINTENANCE'
        self.room_102.save(update_fields=['lifecycle_status', 'operational_status'])

        availability = self.availability()

        self.assertEqual([day.total_units for day in availability], [1, 1])


class RoomAuthorizationTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Utama', address='Jakarta', phone='1', email='utama@example.com'
        )
        self.other_hotel = Hotel.objects.create(
            name='Hotel Lain', address='Bandung', phone='2', email='lain@example.com'
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Standard',
            base_price=Decimal('250000'),
            capacity=2,
        )
        self.other_category = RoomCategory.objects.create(
            hotel=self.other_hotel,
            name='Rahasia',
            base_price=Decimal('500000'),
            capacity=2,
        )
        self.room = Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='101'
        )
        self.other_room = Room.objects.create(
            hotel=self.other_hotel, category=self.other_category, room_number='901'
        )
        self.manager = User.objects.create_user('room-manager', password='password123')
        Employee.objects.create(user=self.manager, hotel=self.hotel, role='MANAGER')
        self.frontdesk = User.objects.create_user('room-frontdesk', password='password123')
        Employee.objects.create(user=self.frontdesk, hotel=self.hotel, role='FRONTDESK')

    def test_frontdesk_can_view_room_inventory_without_management_actions(self):
        self.client.force_login(self.frontdesk)

        response = self.client.get(reverse('rooms:room_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '101')
        self.assertNotContains(response, '901')
        self.assertNotContains(response, 'Tambah kamar')
        self.assertNotContains(response, 'Kelola kategori')
        self.assertNotContains(response, 'Hapus')

    def test_frontdesk_cannot_create_edit_or_delete_room_configuration(self):
        self.client.force_login(self.frontdesk)
        original_number = self.room.room_number

        responses = (
            self.client.get(reverse('rooms:room_add')),
            self.client.post(reverse('rooms:room_edit', args=[self.room.id]), {
                'room_number': '999',
                'category_id': self.category.id,
                'operational_status': 'READY',
            }),
            self.client.post(reverse('rooms:room_delete', args=[self.room.id])),
            self.client.post(reverse('rooms:room_retire', args=[self.room.id]), {
                'reason': 'Tidak berwenang',
            }),
            self.client.post(reverse('rooms:room_restore', args=[self.room.id])),
            self.client.get(reverse('rooms:category_list')),
            self.client.post(reverse('rooms:category_add'), {
                'name': 'Tidak Boleh', 'base_price': '100000', 'capacity': '2',
            }),
        )

        self.assertTrue(all(response.status_code == 403 for response in responses))
        self.room.refresh_from_db()
        self.assertEqual(self.room.room_number, original_number)
        self.assertFalse(RoomCategory.objects.filter(
            hotel=self.hotel, name='Tidak Boleh'
        ).exists())

    def test_manager_cannot_read_or_mutate_another_hotels_room_objects(self):
        self.client.force_login(self.manager)

        edit_response = self.client.get(reverse(
            'rooms:room_edit', args=[self.other_room.id]
        ))
        delete_response = self.client.post(reverse(
            'rooms:room_delete', args=[self.other_room.id]
        ))
        retire_response = self.client.post(reverse(
            'rooms:room_retire', args=[self.other_room.id]
        ), {'reason': 'Percobaan lintas tenant'})
        restore_response = self.client.post(reverse(
            'rooms:room_restore', args=[self.other_room.id]
        ))
        category_response = self.client.post(reverse(
            'rooms:category_edit', args=[self.other_category.id]
        ), {
            'name': 'Terbocor', 'base_price': '1', 'capacity': '1',
        })

        self.assertEqual(edit_response.status_code, 404)
        self.assertEqual(delete_response.status_code, 404)
        self.assertEqual(retire_response.status_code, 404)
        self.assertEqual(restore_response.status_code, 404)
        self.assertEqual(category_response.status_code, 404)
        self.other_room.refresh_from_db()
        self.other_category.refresh_from_db()
        self.assertEqual(self.other_room.room_number, '901')
        self.assertEqual(self.other_category.name, 'Rahasia')

    def test_delete_actions_are_post_only_and_confirmation_is_read_only(self):
        self.client.force_login(self.manager)

        room_confirmation = self.client.get(reverse(
            'rooms:room_delete_confirm', args=[self.room.id]
        ))
        room_action_get = self.client.get(reverse(
            'rooms:room_delete', args=[self.room.id]
        ))
        category_confirmation = self.client.get(reverse(
            'rooms:category_delete_confirm', args=[self.category.id]
        ))
        category_action_get = self.client.get(reverse(
            'rooms:category_delete', args=[self.category.id]
        ))

        self.assertEqual(room_confirmation.status_code, 200)
        self.assertEqual(room_action_get.status_code, 405)
        self.assertEqual(category_confirmation.status_code, 200)
        self.assertEqual(category_action_get.status_code, 405)
        self.assertTrue(Room.objects.filter(pk=self.room.id).exists())
        self.assertTrue(RoomCategory.objects.filter(pk=self.category.id).exists())

    def test_platform_admin_has_no_implicit_operational_hotel_access(self):
        platform_admin = User.objects.create_superuser(
            'room-platform', 'platform@example.com', 'password123'
        )
        self.client.force_login(platform_admin)

        response = self.client.get(reverse('rooms:room_list'))

        self.assertRedirects(response, reverse('dashboard:dashboard'))

    def test_room_add_with_empty_fields_stays_on_form_with_inline_errors(self):
        self.client.force_login(self.manager)
        room_count = Room.objects.filter(hotel=self.hotel).count()

        response = self.client.post(reverse('rooms:room_add'), {})

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rooms/form.html')
        self.assertContains(response, 'Periksa kembali data yang ditandai di bawah.')
        self.assertContains(response, 'room-number-error')
        self.assertContains(response, 'room-category-error')
        self.assertEqual(Room.objects.filter(hotel=self.hotel).count(), room_count)

    def test_room_add_with_foreign_category_shows_error_instead_of_404(self):
        self.client.force_login(self.manager)

        response = self.client.post(reverse('rooms:room_add'), {
            'room_number': '202',
            'category_id': self.other_category.id,
            'operational_status': 'READY',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Masukkan pilihan yang valid')
        self.assertFalse(Room.objects.filter(hotel=self.hotel, room_number='202').exists())

    def test_category_add_with_empty_fields_stays_on_form_with_inline_errors(self):
        self.client.force_login(self.manager)
        category_count = RoomCategory.objects.filter(hotel=self.hotel).count()

        response = self.client.post(reverse('rooms:category_add'), {
            'name': '', 'description': 'Tetap di form', 'base_price': '', 'capacity': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rooms/category_form.html')
        self.assertContains(response, 'Nama kategori wajib diisi.')
        self.assertContains(response, 'Tarif dasar wajib diisi.')
        self.assertContains(response, 'Kapasitas maksimal wajib diisi.')
        self.assertContains(response, 'Tetap di form')
        self.assertEqual(RoomCategory.objects.filter(hotel=self.hotel).count(), category_count)

    def test_invalid_room_and_category_edits_do_not_mutate_existing_records(self):
        self.client.force_login(self.manager)

        room_response = self.client.post(reverse('rooms:room_edit', args=[self.room.id]), {
            'room_number': '', 'category_id': '', 'operational_status': '', 'reason': '',
        })
        category_response = self.client.post(
            reverse('rooms:category_edit', args=[self.category.id]),
            {'name': '', 'description': 'Tidak tersimpan', 'base_price': '-1', 'capacity': '0'},
        )

        self.assertEqual(room_response.status_code, 200)
        self.assertEqual(category_response.status_code, 200)
        self.room.refresh_from_db()
        self.category.refresh_from_db()
        self.assertEqual(self.room.room_number, '101')
        self.assertEqual(self.category.name, 'Standard')
        self.assertNotEqual(self.category.description, 'Tidak tersimpan')

    def test_valid_room_and_category_forms_still_save_expected_values(self):
        self.client.force_login(self.manager)

        category_response = self.client.post(reverse('rooms:category_add'), {
            'name': 'Suite', 'description': 'Kamar luas',
            'base_price': '750000', 'capacity': '3',
        })
        suite = RoomCategory.objects.get(hotel=self.hotel, name='Suite')
        room_response = self.client.post(reverse('rooms:room_add'), {
            'room_number': '202', 'category_id': suite.id,
            'operational_status': 'READY',
        })

        self.assertRedirects(category_response, reverse('rooms:category_list'))
        self.assertRedirects(room_response, reverse('rooms:room_list'))
        self.assertEqual(suite.base_price, Decimal('750000'))
        self.assertTrue(Room.objects.filter(
            hotel=self.hotel, room_number='202', category=suite
        ).exists())

    def test_category_edit_displays_unscaled_existing_price(self):
        self.client.force_login(self.manager)

        response = self.client.get(reverse('rooms:category_edit', args=[self.category.id]))

        self.assertContains(response, 'value="250000"')
        self.assertNotContains(response, 'value="25000000"')

    def test_frontdesk_does_not_see_retired_rooms(self):
        self.room.lifecycle_status = Room.LifecycleStatus.RETIRED
        self.room.operational_status = 'MAINTENANCE'
        self.room.save(update_fields=['lifecycle_status', 'operational_status'])
        self.client.force_login(self.frontdesk)

        response = self.client.get(reverse('rooms:room_list'))

        self.assertNotContains(response, '101')

    def test_used_room_is_archived_and_history_is_preserved(self):
        guest = Guest.objects.create(hotel=self.hotel, first_name='Riwayat', phone='0801')
        booking = Booking.objects.create(
            hotel=self.hotel,
            guest=guest,
            booking_reference='ROOM-HISTORY',
            check_in_date=date(2026, 8, 1),
            check_out_date=date(2026, 8, 2),
            status='CHECKED_OUT',
        )
        item = BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('250000'),
        )

        with self.assertRaises(RoomLifecycleError):
            delete_unused_room(hotel=self.hotel, room_id=self.room.id)
        retire_room(
            hotel=self.hotel,
            room_id=self.room.id,
            actor=self.manager,
            reason='Kamar dialihfungsikan.',
        )

        self.room.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(self.room.lifecycle_status, Room.LifecycleStatus.RETIRED)
        self.assertEqual(self.room.operational_status, 'MAINTENANCE')
        self.assertEqual(self.room.retired_by, self.manager)
        self.assertEqual(item.room, self.room)

    def test_room_with_active_booking_cannot_be_archived_or_made_unavailable(self):
        guest = Guest.objects.create(hotel=self.hotel, first_name='Aktif', phone='0802')
        booking = Booking.objects.create(
            hotel=self.hotel,
            guest=guest,
            booking_reference='ROOM-ACTIVE',
            check_in_date=date(2026, 9, 10),
            check_out_date=date(2026, 9, 12),
            status='CONFIRMED',
        )
        BookingItem.objects.create(
            booking=booking,
            room_category=self.category,
            room=self.room,
            price_per_night=Decimal('250000'),
        )

        with self.assertRaises(RoomLifecycleError):
            retire_room(
                hotel=self.hotel,
                room_id=self.room.id,
                actor=self.manager,
                reason='Renovasi.',
            )
        with self.assertRaises(RoomLifecycleError):
            update_room_configuration(
                hotel=self.hotel,
                room_id=self.room.id,
                room_number=self.room.room_number,
                category_id=self.category.id,
                operational_status='MAINTENANCE',
                actor=self.manager,
                reason='Kamar masuk perawatan.',
            )

    def test_restored_room_requires_maintenance_inspection(self):
        retire_room(
            hotel=self.hotel,
            room_id=self.room.id,
            actor=self.manager,
            reason='Ditutup sementara.',
        )

        restore_room(hotel=self.hotel, room_id=self.room.id, actor=self.manager)

        self.room.refresh_from_db()
        self.assertEqual(self.room.lifecycle_status, Room.LifecycleStatus.ACTIVE)
        self.assertEqual(self.room.operational_status, 'MAINTENANCE')
        self.assertIsNone(self.room.retired_at)
        history = self.room.change_history.first()
        self.assertEqual(history.action, RoomChangeHistory.Action.RESTORED)
        self.assertEqual(history.actor, self.manager)
        self.assertEqual(history.previous_lifecycle_status, Room.LifecycleStatus.RETIRED)
        self.assertEqual(history.current_lifecycle_status, Room.LifecycleStatus.ACTIVE)

    def test_room_configuration_change_records_before_and_after_snapshot(self):
        update_room_configuration(
            hotel=self.hotel,
            room_id=self.room.id,
            room_number='101A',
            category_id=self.category.id,
            operational_status='DIRTY',
            actor=self.manager,
            reason='Kamar menunggu pembersihan.',
        )

        history = self.room.change_history.get(action=RoomChangeHistory.Action.UPDATED)
        self.assertEqual(history.actor, self.manager)
        self.assertEqual(history.previous_room_number, '101')
        self.assertEqual(history.current_room_number, '101A')
        self.assertEqual(history.previous_operational_status, 'READY')
        self.assertEqual(history.current_operational_status, 'DIRTY')
        self.assertEqual(history.reason, 'Kamar menunggu pembersihan.')

    def test_room_configuration_change_requires_audit_reason(self):
        with self.assertRaisesMessage(RoomLifecycleError, 'Alasan perubahan'):
            update_room_configuration(
                hotel=self.hotel,
                room_id=self.room.id,
                room_number='101A',
                category_id=self.category.id,
                operational_status='READY',
                actor=self.manager,
                reason='',
            )

        self.room.refresh_from_db()
        self.assertEqual(self.room.room_number, '101')
        self.assertFalse(self.room.change_history.exists())

    def test_room_with_change_history_is_archived_instead_of_deleted(self):
        update_room_configuration(
            hotel=self.hotel,
            room_id=self.room.id,
            room_number='101A',
            category_id=self.category.id,
            operational_status='READY',
            actor=self.manager,
            reason='Penomoran lantai diperbarui.',
        )

        with self.assertRaises(RoomLifecycleError):
            delete_unused_room(hotel=self.hotel, room_id=self.room.id)

        self.assertTrue(Room.objects.filter(pk=self.room.id).exists())


class RoomDatabaseIntegrityTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Constraint Hotel', address='Jakarta', phone='1', email='constraint@example.com'
        )
        self.other_hotel = Hotel.objects.create(
            name='Other Constraint Hotel', address='Bandung', phone='2', email='other-constraint@example.com'
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel, name='Deluxe', base_price=Decimal('300000'), capacity=2
        )

    def test_category_name_is_unique_case_insensitively_per_hotel(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RoomCategory.objects.create(
                hotel=self.hotel,
                name='deluxe',
                base_price=Decimal('350000'),
                capacity=2,
            )

        RoomCategory.objects.create(
            hotel=self.other_hotel,
            name='deluxe',
            base_price=Decimal('350000'),
            capacity=2,
        )

    def test_retired_room_must_be_in_maintenance(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Room.objects.create(
                hotel=self.hotel,
                category=self.category,
                room_number='101',
                lifecycle_status=Room.LifecycleStatus.RETIRED,
                operational_status='READY',
            )

    def test_room_rejects_category_from_another_hotel_on_model_validation(self):
        other_category = RoomCategory.objects.create(
            hotel=self.other_hotel,
            name='Standard',
            base_price=Decimal('200000'),
            capacity=2,
        )
        room = Room(
            hotel=self.hotel,
            category=other_category,
            room_number='101',
        )

        with self.assertRaises(ValidationError):
            room.full_clean()
