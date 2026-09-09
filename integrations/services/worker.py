from dataclasses import dataclass

from django.conf import settings

from integrations.services.inbound import eligible_inbound_events, process_inbound_event
from integrations.services.health import touch_distribution_worker_heartbeat
from integrations.services.outbound import (
    eligible_outbound_jobs,
    process_outbound_job,
    recover_stale_outbound_jobs,
)


class DistributionWorkerError(ValueError):
    pass


@dataclass(frozen=True)
class DistributionWorkerCycleResult:
    inbound_count: int
    outbound_count: int
    recovered_outbound_count: int

    @property
    def did_work(self):
        return any((
            self.inbound_count,
            self.outbound_count,
            self.recovered_outbound_count,
        ))


def run_distribution_worker_cycle(*, inbound_limit, outbound_limit):
    """Process one bounded distribution cycle.

    Inbound events run first so an OTA reservation can create its availability
    outbox job and allow it to be sent in the same worker cycle. The individual
    services own locking, idempotency, and retry decisions.
    """
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise DistributionWorkerError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    if inbound_limit < 1 or outbound_limit < 1:
        raise DistributionWorkerError('Batas batch worker minimal satu.')

    recovered_outbound_count = recover_stale_outbound_jobs()
    inbound_ids = list(eligible_inbound_events().values_list('id', flat=True)[:inbound_limit])
    for event_id in inbound_ids:
        process_inbound_event(event_id)

    outbound_ids = list(eligible_outbound_jobs().values_list('id', flat=True)[:outbound_limit])
    for job_id in outbound_ids:
        process_outbound_job(job_id)

    result = DistributionWorkerCycleResult(
        inbound_count=len(inbound_ids),
        outbound_count=len(outbound_ids),
        recovered_outbound_count=recovered_outbound_count,
    )
    touch_distribution_worker_heartbeat()
    return result
