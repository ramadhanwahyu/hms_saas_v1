from datetime import date
from decimal import Decimal
import json

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Employee, Hotel
from integrations.adapters.fake import (
    encode_fake_event,
    get_fake_distribution_state,
    reset_fake_distribution_states,
)
from integrations.contracts import (
    NormalizedGuest,
    NormalizedReservationEvent,
    NormalizedReservationItem,
    ReservationEventType,
)
from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    InboundEvent,
    IntegrationAuditLog,
    OutboundSyncJob,
)
from integrations.services.worker import DistributionWorkerError, run_distribution_worker_cycle
from integrations.services.inbound import InboundIntegrationError, process_inbound_event
from integrations.services.outbound import OutboundIntegrationError, process_outbound_job
from rooms.models import Room, RoomCategory


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class DistributionOperationsViewTests(TestCase):
    def setUp(self):
        reset_fake_distribution_states()
        self.hotel = Hotel.objects.create(
            name='Hotel UI', address='Jakarta', phone='021', email='ui@example.com'
        )
        self.other_hotel = Hotel.objects.create(
            name='Hotel Rahasia',
            address='Bandung',
            phone='022',
            email='secret@example.com',
        )
        self.category = RoomCategory.objects.create(
            hotel=self.hotel, name='Deluxe', base_price=Decimal('300000')
        )
        self.other_category = RoomCategory.objects.create(
            hotel=self.other_hotel, name='Suite Rahasia', base_price=Decimal('500000')
        )
        Room.objects.create(
            hotel=self.hotel, category=self.category, room_number='101'
        )
        Room.objects.create(
            hotel=self.other_hotel, category=self.other_category, room_number='901'
        )
        self.manager = User.objects.create_user('manager', password='test')
        Employee.objects.create(
            user=self.manager, hotel=self.hotel, role='MANAGER'
        )
        self.frontdesk = User.objects.create_user('frontdesk', password='test')
        Employee.objects.create(
            user=self.frontdesk, hotel=self.hotel, role='FRONTDESK'
        )
        self.connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            provider_type=DistributionConnection.ProviderType.CHANNEL_MANAGER,
            display_name='Provider Hotel UI',
            external_property_id='HOTEL-UI',
            is_active=True,
        )
        self.other_connection = DistributionConnection.objects.create(
            hotel=self.other_hotel,
            provider_code='fake',
            provider_type=DistributionConnection.ProviderType.OTA_DIRECT,
            display_name='Provider Rahasia',
            external_property_id='HOTEL-SECRET',
            is_active=True,
        )
        self.mapping = DistributionRoomTypeMapping.objects.create(
            connection=self.connection,
            room_category=self.category,
            external_room_type_id='DELUXE-REMOTE',
        )
        DistributionRoomTypeMapping.objects.create(
            connection=self.other_connection,
            room_category=self.other_category,
            external_room_type_id='SECRET-REMOTE',
        )
        OutboundSyncJob.objects.all().delete()
        self.client.force_login(self.manager)

    def fake_webhook_payload(self, *, event_key='webhook-event-1'):
        return encode_fake_event(NormalizedReservationEvent(
            idempotency_key=event_key,
            external_event_id=f'remote-{event_key}',
            external_reservation_id='WEBHOOK-RESERVATION-1',
            event_type=ReservationEventType.CREATED,
            remote_status='CONFIRMED',
            remote_revision='1',
            occurred_at=None,
            check_in_date=date(2026, 10, 10),
            check_out_date=date(2026, 10, 12),
            guest=NormalizedGuest(first_name='Webhook Guest'),
            items=(NormalizedReservationItem(
                external_item_id='WEBHOOK-ITEM-1',
                external_room_type_id='DELUXE-REMOTE',
                price_per_night=Decimal('300000'),
                guest_name='Webhook Guest',
            ),),
            total_amount=Decimal('600000'),
            upstream_channel='Fake Webhook',
        ))

    def webhook_url(self, connection=None):
        return reverse('integrations:inbound_webhook', kwargs={
            'webhook_public_id': (connection or self.connection).webhook_public_id,
        })

    def test_webhook_accepts_valid_event_without_login_or_booking_processing(self):
        self.client.logout()

        response = self.client.post(
            self.webhook_url(),
            data=self.fake_webhook_payload(),
            content_type='application/json',
            headers={'X-Fake-Signature': 'fake-signature'},
        )

        event = InboundEvent.objects.get(connection=self.connection)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {'status': 'accepted'})
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertEqual(event.status, InboundEvent.Status.PENDING)
        self.assertEqual(self.hotel.bookings.count(), 0)

    def test_webhook_duplicate_is_acknowledged_without_creating_second_event(self):
        payload = self.fake_webhook_payload()
        kwargs = {
            'data': payload,
            'content_type': 'application/json',
            'headers': {'X-Fake-Signature': 'fake-signature'},
        }

        first = self.client.post(self.webhook_url(), **kwargs)
        duplicate = self.client.post(self.webhook_url(), **kwargs)

        self.assertEqual(first.status_code, 202)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json(), {'status': 'duplicate'})
        self.assertEqual(InboundEvent.objects.filter(connection=self.connection).count(), 1)

    def test_webhook_rejects_invalid_signature_without_persisting_event(self):
        response = self.client.post(
            self.webhook_url(),
            data=self.fake_webhook_payload(),
            content_type='application/json',
            headers={'X-Fake-Signature': 'invalid'},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(InboundEvent.objects.filter(connection=self.connection).count(), 0)

    def test_webhook_rejects_invalid_payload(self):
        response = self.client.post(
            self.webhook_url(),
            data=json.dumps({'unexpected': 'payload'}),
            content_type='application/json',
            headers={'X-Fake-Signature': 'fake-signature'},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(InboundEvent.objects.filter(connection=self.connection).count(), 0)

    def test_webhook_connection_identifier_is_not_a_hotel_identifier(self):
        response = self.client.post(
            self.webhook_url(self.other_connection),
            data=self.fake_webhook_payload(),
            content_type='application/json',
            headers={'X-Fake-Signature': 'invalid'},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(InboundEvent.objects.filter(connection=self.other_connection).count(), 0)

    def test_connection_list_only_shows_current_hotel(self):
        response = self.client.get(reverse('integrations:connection_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Provider Hotel UI')
        self.assertNotContains(response, 'Provider Rahasia')
        self.assertNotContains(response, 'Hotel Rahasia')

    def test_frontdesk_cannot_open_integration_operations(self):
        self.client.force_login(self.frontdesk)

        response = self.client.get(reverse('integrations:connection_list'))

        self.assertEqual(response.status_code, 403)

    def test_other_hotel_connection_returns_404(self):
        response = self.client.get(reverse(
            'integrations:connection_detail', args=[self.other_connection.id]
        ))

        self.assertEqual(response.status_code, 404)

    def test_connection_detail_renders_mapping_and_fake_simulator_action(self):
        response = self.client.get(reverse(
            'integrations:connection_detail', args=[self.connection.id]
        ))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'DELUXE-REMOTE')
        self.assertContains(response, 'Simulasi reservation')

    def test_manager_can_create_direct_ota_metadata_connection(self):
        response = self.client.post(reverse('integrations:connection_create'), {
            'display_name': 'OTA Direct Pilot',
            'provider_type': DistributionConnection.ProviderType.OTA_DIRECT,
            'provider_code': 'fake',
            'external_property_id': 'OTA-PROPERTY-1',
            'environment': DistributionConnection.Environment.FAKE,
        })

        created = DistributionConnection.objects.get(
            hotel=self.hotel,
            external_property_id='OTA-PROPERTY-1',
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            created.provider_type,
            DistributionConnection.ProviderType.OTA_DIRECT,
        )
        self.assertFalse(created.is_active)
        audit = IntegrationAuditLog.objects.get(
            connection=created,
            action=IntegrationAuditLog.Action.CONNECTION_CREATED,
        )
        self.assertEqual(audit.actor, self.manager)
        self.assertEqual(audit.hotel, self.hotel)

    def test_mapping_form_rejects_category_from_other_hotel(self):
        response = self.client.post(reverse(
            'integrations:mapping_create', args=[self.connection.id]
        ), {
            'room_category': self.other_category.id,
            'external_room_type_id': 'CROSS-TENANT',
            'external_name': 'Invalid',
            'is_active': 'on',
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(DistributionRoomTypeMapping.objects.filter(
            connection=self.connection,
            external_room_type_id='CROSS-TENANT',
        ).exists())

    def test_retry_outbound_only_requeues_and_does_not_call_adapter(self):
        job = OutboundSyncJob.objects.create(
            connection=self.connection,
            room_category=self.category,
            date_from=date(2026, 10, 10),
            date_to=date(2026, 10, 12),
            status=OutboundSyncJob.Status.FAILED,
            last_error='provider down',
        )

        response = self.client.post(reverse(
            'integrations:retry_outbound', args=[self.connection.id, job.id]
        ))

        job.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(job.status, OutboundSyncJob.Status.PENDING)
        self.assertEqual(
            get_fake_distribution_state(self.connection).received_availability,
            [],
        )
        self.assertTrue(IntegrationAuditLog.objects.filter(
            connection=self.connection,
            action=IntegrationAuditLog.Action.OUTBOUND_REQUEUED,
            actor=self.manager,
        ).exists())

    def test_retry_cannot_mutate_event_from_other_hotel(self):
        event = InboundEvent.objects.create(
            connection=self.other_connection,
            idempotency_key='secret-event',
            event_type=InboundEvent.EventType.RESERVATION_CREATED,
            status=InboundEvent.Status.BLOCKED,
            normalized_payload={'external_reservation_id': 'SECRET'},
        )

        response = self.client.post(reverse(
            'integrations:retry_inbound', args=[self.connection.id, event.id]
        ))

        event.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(event.status, InboundEvent.Status.BLOCKED)

    def test_reconciliation_action_only_enqueues_selected_hotel_connection(self):
        response = self.client.post(reverse(
            'integrations:reconcile_availability', args=[self.connection.id]
        ))

        self.assertEqual(response.status_code, 302)
        self.assertTrue(OutboundSyncJob.objects.filter(
            connection=self.connection,
            room_category=self.category,
        ).exists())
        self.assertFalse(OutboundSyncJob.objects.filter(
            connection=self.other_connection,
        ).exists())

    def test_fake_simulator_stores_event_without_processing_booking_in_request(self):
        response = self.client.post(reverse(
            'integrations:simulate_fake_reservation', args=[self.connection.id]
        ), {
            'event_type': ReservationEventType.CREATED,
            'external_reservation_id': 'FAKE-UI-1',
            'remote_revision': '1',
            'check_in_date': '2026-10-10',
            'check_out_date': '2026-10-12',
            'guest_first_name': 'Tamu Simulator',
            'external_room_type_id': 'DELUXE-REMOTE',
            'price_per_night': '300000',
            'total_amount': '600000',
        })

        event = InboundEvent.objects.get(
            connection=self.connection,
            external_reservation_id='FAKE-UI-1',
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(event.status, InboundEvent.Status.PENDING)
        self.assertEqual(self.hotel.bookings.count(), 0)
        self.assertTrue(IntegrationAuditLog.objects.filter(
            connection=self.connection,
            action=IntegrationAuditLog.Action.FAKE_EVENT_INGESTED,
            target_id=str(event.id),
        ).exists())

    def test_fake_simulator_is_not_available_for_other_adapter(self):
        non_fake = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='future-ota',
            provider_type=DistributionConnection.ProviderType.OTA_DIRECT,
            display_name='Future OTA',
            external_property_id='OTA-2',
        )

        response = self.client.get(reverse(
            'integrations:simulate_fake_reservation', args=[non_fake.id]
        ))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(InboundEvent.objects.filter(connection=non_fake).count(), 0)


class DistributionDisabledReleaseTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Tanpa Integrasi',
            address='Jakarta',
            phone='021',
            email='disabled@example.com',
        )
        self.user = User.objects.create_user('disabled-manager', password='password123')
        Employee.objects.create(user=self.user, hotel=self.hotel, role='MANAGER')
        self.category = RoomCategory.objects.create(
            hotel=self.hotel,
            name='Standard',
            base_price=Decimal('250000'),
        )
        self.client.force_login(self.user)

    def test_routes_and_navigation_are_hidden_when_feature_is_disabled(self):
        response = self.client.get(reverse('integrations:connection_list'))
        dashboard = self.client.get(reverse('dashboard:dashboard'))

        self.assertEqual(response.status_code, 404)
        self.assertNotContains(dashboard, 'Integrasi Distribusi')

    def test_disabled_feature_creates_no_outbox_and_worker_refuses_to_run(self):
        connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Koneksi nonaktif rilis',
            external_property_id='DISABLED-1',
            is_active=True,
        )
        DistributionRoomTypeMapping.objects.create(
            connection=connection,
            room_category=self.category,
            external_room_type_id='STANDARD',
            is_active=True,
        )

        self.assertFalse(OutboundSyncJob.objects.exists())
        with self.assertRaises(DistributionWorkerError):
            run_distribution_worker_cycle(inbound_limit=10, outbound_limit=10)

    def test_all_distribution_management_commands_refuse_to_run(self):
        command_arguments = (
            ('run_distribution_worker', '--once'),
            ('process_inbound_events',),
            ('process_outbound_sync',),
            ('reconcile_distribution_availability',),
            ('check_distribution_health',),
        )

        for arguments in command_arguments:
            with self.subTest(command=arguments[0]), self.assertRaises(CommandError):
                call_command(*arguments, verbosity=0)

    def test_direct_provider_processing_services_refuse_to_run(self):
        with self.assertRaises(InboundIntegrationError):
            process_inbound_event(999999)
        with self.assertRaises(OutboundIntegrationError):
            process_outbound_job(999999)
