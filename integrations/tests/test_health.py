from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Hotel
from integrations.models import DistributionConnection, InboundEvent
from integrations.services.health import (
    get_distribution_health,
    touch_distribution_worker_heartbeat,
)


@override_settings(DISTRIBUTION_INTEGRATIONS_ENABLED=True)
class DistributionHealthTests(TestCase):
    def setUp(self):
        self.hotel = Hotel.objects.create(
            name='Hotel Health',
            address='Jakarta',
            phone='021',
            email='health@example.com',
        )
        self.connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Fake Health',
            external_property_id='HEALTH-HOTEL',
            is_active=True,
        )

    def test_recent_heartbeat_without_backlog_is_healthy(self):
        now = timezone.now()
        touch_distribution_worker_heartbeat(seen_at=now)

        health = get_distribution_health(now=now + timedelta(seconds=1))

        self.assertTrue(health.healthy)
        self.assertTrue(health.worker_healthy)

    def test_missing_heartbeat_is_unhealthy(self):
        health = get_distribution_health()

        self.assertFalse(health.healthy)
        self.assertFalse(health.worker_healthy)

    def test_blocked_active_event_is_reported_but_inactive_connection_is_ignored(self):
        InboundEvent.objects.create(
            connection=self.connection,
            idempotency_key='blocked-active',
            event_type=InboundEvent.EventType.RESERVATION_CREATED,
            normalized_payload={},
            status=InboundEvent.Status.BLOCKED,
        )
        inactive_connection = DistributionConnection.objects.create(
            hotel=self.hotel,
            provider_code='fake',
            display_name='Inactive Health',
            external_property_id='INACTIVE-HEALTH-HOTEL',
            is_active=False,
        )
        InboundEvent.objects.create(
            connection=inactive_connection,
            idempotency_key='blocked-inactive',
            event_type=InboundEvent.EventType.RESERVATION_CREATED,
            normalized_payload={},
            status=InboundEvent.Status.BLOCKED,
        )
        touch_distribution_worker_heartbeat()

        health = get_distribution_health()

        self.assertFalse(health.healthy)
        self.assertEqual(health.inbound_blocked_count, 1)

    def test_json_health_command_is_machine_readable(self):
        touch_distribution_worker_heartbeat()
        output = StringIO()

        call_command('check_distribution_health', '--json', stdout=output)

        self.assertIn('"healthy": true', output.getvalue())
