from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from core.services import operational_hotel_filter
from integrations.models import (
    DistributionWorkerHeartbeat,
    InboundEvent,
    OutboundSyncJob,
)


@dataclass(frozen=True)
class DistributionHealth:
    worker_healthy: bool
    inbound_overdue_count: int
    outbound_overdue_count: int
    inbound_failed_count: int
    inbound_blocked_count: int
    outbound_failed_count: int

    @property
    def healthy(self):
        return (
            self.worker_healthy
            and not self.inbound_overdue_count
            and not self.outbound_overdue_count
            and not self.inbound_failed_count
            and not self.inbound_blocked_count
            and not self.outbound_failed_count
        )

    def as_dict(self):
        return {
            'healthy': self.healthy,
            'worker_healthy': self.worker_healthy,
            'inbound_overdue_count': self.inbound_overdue_count,
            'outbound_overdue_count': self.outbound_overdue_count,
            'inbound_failed_count': self.inbound_failed_count,
            'inbound_blocked_count': self.inbound_blocked_count,
            'outbound_failed_count': self.outbound_failed_count,
        }


def touch_distribution_worker_heartbeat(*, worker_name=None, seen_at=None):
    worker_name = worker_name or getattr(settings, 'DISTRIBUTION_WORKER_NAME', 'default')
    seen_at = seen_at or timezone.now()
    heartbeat, _ = DistributionWorkerHeartbeat.objects.update_or_create(
        worker_name=worker_name,
        defaults={'last_seen_at': seen_at},
    )
    return heartbeat


def get_distribution_health(*, now=None, worker_name=None):
    now = now or timezone.now()
    worker_name = worker_name or getattr(settings, 'DISTRIBUTION_WORKER_NAME', 'default')
    active_connection_filter = Q(connection__is_active=True) & operational_hotel_filter(
        prefix='connection__hotel__'
    )
    heartbeat = DistributionWorkerHeartbeat.objects.filter(
        worker_name=worker_name
    ).only('last_seen_at').first()
    health_timeout = timedelta(seconds=getattr(
        settings, 'DISTRIBUTION_WORKER_HEALTH_TIMEOUT_SECONDS', 30
    ))
    worker_healthy = bool(
        heartbeat and heartbeat.last_seen_at >= now - health_timeout
    )
    inbound_cutoff = now - timedelta(seconds=getattr(
        settings, 'DISTRIBUTION_INBOUND_MAX_PENDING_SECONDS', 60
    ))
    outbound_cutoff = now - timedelta(seconds=getattr(
        settings, 'DISTRIBUTION_OUTBOUND_MAX_PENDING_SECONDS', 300
    ))
    inbound = InboundEvent.objects.filter(active_connection_filter)
    outbound = OutboundSyncJob.objects.filter(active_connection_filter)
    return DistributionHealth(
        worker_healthy=worker_healthy,
        inbound_overdue_count=inbound.filter(
            status=InboundEvent.Status.PENDING,
            received_at__lt=inbound_cutoff,
        ).count(),
        outbound_overdue_count=outbound.filter(
            status=OutboundSyncJob.Status.PENDING,
            created_at__lt=outbound_cutoff,
        ).count(),
        inbound_failed_count=inbound.filter(status=InboundEvent.Status.FAILED).count(),
        inbound_blocked_count=inbound.filter(status=InboundEvent.Status.BLOCKED).count(),
        outbound_failed_count=outbound.filter(status=OutboundSyncJob.Status.FAILED).count(),
    )
