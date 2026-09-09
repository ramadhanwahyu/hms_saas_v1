from dataclasses import dataclass
from datetime import timedelta
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.services import operational_hotel_filter
from integrations.adapters import AdapterNotFoundError, adapter_registry
from integrations.contracts import (
    AdapterCapability,
    AdapterPushResult,
    NormalizedAvailability,
)
from integrations.models import (
    DistributionRoomTypeMapping,
    OutboundSyncJob,
)
from rooms.models import RoomCategory
from rooms.services.availability import get_category_availability, validate_stay_dates


DEFAULT_RETRY_SECONDS = 60
MAX_RETRY_SECONDS = 60 * 60


class OutboundIntegrationError(ValueError):
    pass


@dataclass(frozen=True)
class OutboundEnqueueResult:
    jobs: tuple[OutboundSyncJob, ...]


def enqueue_availability_sync(
    *, hotel, room_category, date_from, date_to, connection=None
):
    """Store one desired-state availability intent per active mapped connection.

    Call this inside the same ``transaction.atomic()`` block as the inventory
    mutation. The function is intentionally a no-op for hotels without an
    active mapping.
    """
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        return OutboundEnqueueResult(jobs=())
    if room_category.hotel_id != hotel.id:
        raise OutboundIntegrationError(
            'Kategori kamar tidak berasal dari hotel yang akan disinkronkan.'
        )
    if connection is not None and connection.hotel_id != hotel.id:
        raise OutboundIntegrationError(
            'Koneksi tidak berasal dari hotel yang akan disinkronkan.'
        )
    if not hotel.is_operational_on():
        return OutboundEnqueueResult(jobs=())
    validate_stay_dates(date_from, date_to)
    with transaction.atomic():
        mappings = DistributionRoomTypeMapping.objects.select_for_update().filter(
            connection__hotel=hotel,
            connection__is_active=True,
            room_category=room_category,
            is_active=True,
        ).filter(
            operational_hotel_filter(prefix='connection__hotel__')
        ).select_related('connection').order_by('id')
        if connection is not None:
            mappings = mappings.filter(connection=connection)
        jobs = []
        for mapping in mappings:
            pending_job = OutboundSyncJob.objects.select_for_update().filter(
                connection=mapping.connection,
                topic=OutboundSyncJob.Topic.AVAILABILITY,
                room_category=room_category,
                status=OutboundSyncJob.Status.PENDING,
                date_from__lte=date_to,
                date_to__gte=date_from,
            ).order_by('created_at').first()
            if pending_job:
                pending_job.date_from = min(pending_job.date_from, date_from)
                pending_job.date_to = max(pending_job.date_to, date_to)
                pending_job.save(update_fields=['date_from', 'date_to'])
                jobs.append(pending_job)
                continue
            jobs.append(OutboundSyncJob.objects.create(
                connection=mapping.connection,
                topic=OutboundSyncJob.Topic.AVAILABILITY,
                room_category=room_category,
                date_from=date_from,
                date_to=date_to,
            ))
        jobs = tuple(jobs)
    return OutboundEnqueueResult(jobs=jobs)


def enqueue_category_horizon(
    *, hotel, room_category, start_date=None, connection=None
):
    start_date = start_date or timezone.localdate()
    horizon_days = getattr(
        settings,
        'DISTRIBUTION_AVAILABILITY_HORIZON_DAYS',
        365,
    )
    if horizon_days < 1:
        raise OutboundIntegrationError(
            'DISTRIBUTION_AVAILABILITY_HORIZON_DAYS minimal satu hari.'
        )
    return enqueue_availability_sync(
        hotel=hotel,
        room_category=room_category,
        date_from=start_date,
        date_to=start_date + timedelta(days=horizon_days),
        connection=connection,
    )


def eligible_outbound_jobs():
    now = timezone.now()
    return OutboundSyncJob.objects.filter(
        Q(status=OutboundSyncJob.Status.PENDING)
        | Q(
            status=OutboundSyncJob.Status.FAILED,
            next_attempt_at__isnull=False,
            next_attempt_at__lte=now,
        )
    ).filter(
        operational_hotel_filter(prefix='connection__hotel__')
    ).order_by('created_at')


def requeue_outbound_job(*, connection, job_id):
    """Requeue a failed job; the external call remains the worker's responsibility."""
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise OutboundIntegrationError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    with transaction.atomic():
        job = OutboundSyncJob.objects.select_for_update().get(
            id=job_id,
            connection=connection,
        )
        if job.status != OutboundSyncJob.Status.FAILED:
            raise OutboundIntegrationError(
                'Hanya outbound job gagal yang dapat dijadwalkan ulang.'
            )
        job.status = OutboundSyncJob.Status.PENDING
        job.next_attempt_at = None
        job.last_error = ''
        job.processed_at = None
        job.processing_started_at = None
        job.lease_token = None
        job.save()
        return job


def recover_stale_outbound_jobs(*, stale_after=None):
    stale_after = stale_after or timedelta(
        seconds=getattr(settings, 'DISTRIBUTION_PROCESSING_TIMEOUT_SECONDS', 900)
    )
    if stale_after <= timedelta(0):
        raise OutboundIntegrationError('Batas job macet harus lebih besar dari nol.')
    now = timezone.now()
    with transaction.atomic():
        stale_jobs = list(OutboundSyncJob.objects.select_for_update().filter(
            status=OutboundSyncJob.Status.PROCESSING,
            processing_started_at__lt=now - stale_after,
        ))
        for job in stale_jobs:
            job.status = OutboundSyncJob.Status.FAILED
            job.next_attempt_at = now if _retry_is_allowed(job.attempt_count) else None
            job.last_error = 'Worker sebelumnya berhenti sebelum menyelesaikan job.'
            job.processing_started_at = None
            job.lease_token = None
            job.save()
        return len(stale_jobs)


def enqueue_availability_reconciliation(*, connection):
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise OutboundIntegrationError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    if not connection.is_active or not connection.hotel.is_operational_on():
        raise OutboundIntegrationError('Koneksi atau hotel tidak aktif.')
    jobs = []
    for mapping in connection.room_type_mappings.filter(is_active=True).select_related(
        'room_category'
    ):
        jobs.extend(enqueue_category_horizon(
            hotel=connection.hotel,
            room_category=mapping.room_category,
            connection=connection,
        ).jobs)
    return OutboundEnqueueResult(jobs=tuple(jobs))


def _retry_at(attempt_count):
    delay_seconds = min(
        DEFAULT_RETRY_SECONDS * (2 ** max(attempt_count - 1, 0)),
        MAX_RETRY_SECONDS,
    )
    return timezone.now() + timedelta(seconds=delay_seconds)


def _retry_is_allowed(attempt_count):
    max_attempts = getattr(settings, 'DISTRIBUTION_MAX_RETRY_ATTEMPTS', 8)
    return max_attempts > 0 and attempt_count < max_attempts


def _finish_failure(
    job_id,
    lease_token,
    message,
    *,
    retryable,
    remote_request_id='',
):
    with transaction.atomic():
        job = OutboundSyncJob.objects.select_for_update().get(id=job_id)
        if (
            job.status != OutboundSyncJob.Status.PROCESSING
            or job.lease_token != lease_token
        ):
            return job
        job.status = OutboundSyncJob.Status.FAILED
        job.last_error = str(message)
        should_retry = retryable and _retry_is_allowed(job.attempt_count)
        job.next_attempt_at = _retry_at(job.attempt_count) if should_retry else None
        job.processed_at = None
        job.processing_started_at = None
        job.lease_token = None
        job.remote_request_id = remote_request_id
        job.save()
        return job


def _finish_success(job_id, lease_token, remote_request_id):
    with transaction.atomic():
        job = OutboundSyncJob.objects.select_for_update().get(id=job_id)
        if (
            job.status != OutboundSyncJob.Status.PROCESSING
            or job.lease_token != lease_token
        ):
            return job
        job.status = OutboundSyncJob.Status.SUCCEEDED
        job.last_error = ''
        job.next_attempt_at = None
        job.processed_at = timezone.now()
        job.processing_started_at = None
        job.lease_token = None
        job.remote_request_id = remote_request_id
        job.save()
        job.connection.last_successful_sync_at = job.processed_at
        job.connection.save(update_fields=['last_successful_sync_at'])
        return job


def process_outbound_job(job_id):
    """Push current canonical availability; never trust a stale payload in the job."""
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise OutboundIntegrationError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
    with transaction.atomic():
        job = OutboundSyncJob.objects.select_for_update().select_related(
            'connection__hotel',
            'room_category',
        ).get(id=job_id)
        if job.status in {
            OutboundSyncJob.Status.SUCCEEDED,
            OutboundSyncJob.Status.PROCESSING,
        }:
            return job
        if (
            job.status == OutboundSyncJob.Status.FAILED
            and (
                job.next_attempt_at is None
                or job.next_attempt_at > timezone.now()
            )
        ):
            return job
        lease_token = uuid.uuid4()
        attempt_started_at = timezone.now()
        job.status = OutboundSyncJob.Status.PROCESSING
        job.attempt_count += 1
        job.last_error = ''
        job.next_attempt_at = None
        job.processing_started_at = attempt_started_at
        job.last_attempt_at = attempt_started_at
        job.lease_token = lease_token
        job.save()
        connection = job.connection
        room_category = job.room_category
        date_from = job.date_from
        date_to = job.date_to
        idempotency_key = str(job.idempotency_key)

    if not connection.is_active or not connection.hotel.is_operational_on():
        return _finish_failure(
            job_id,
            lease_token,
            'Koneksi atau hotel tidak aktif.',
            retryable=False,
        )
    mapping = DistributionRoomTypeMapping.objects.filter(
        connection=connection,
        room_category=room_category,
        is_active=True,
    ).first()
    if not mapping:
        return _finish_failure(
            job_id,
            lease_token,
            'Mapping room type tidak aktif atau tidak ditemukan.',
            retryable=False,
        )
    external_room_type_id = mapping.external_room_type_id
    try:
        definition = adapter_registry.get(connection.provider_code)
    except AdapterNotFoundError as exc:
        return _finish_failure(
            job_id,
            lease_token,
            exc,
            retryable=False,
        )
    if AdapterCapability.OUTBOUND_AVAILABILITY not in definition.capabilities:
        return _finish_failure(
            job_id,
            lease_token,
            'Adapter tidak mendukung outbound availability.',
            retryable=False,
        )

    try:
        availability = get_category_availability(
            hotel=connection.hotel,
            room_category=room_category,
            check_in_date=date_from,
            check_out_date=date_to,
        )
        records = tuple(
            NormalizedAvailability(
                external_room_type_id=external_room_type_id,
                date=day.date,
                available_units=day.available_units,
            )
            for day in availability
        )
        adapter = definition.factory(connection=connection)
        result = adapter.push_availability(
            records=records,
            idempotency_key=idempotency_key,
        )
        if not isinstance(result, AdapterPushResult):
            raise OutboundIntegrationError(
                'Adapter mengembalikan hasil outbound yang tidak valid.'
            )
    except Exception as exc:
        return _finish_failure(
            job_id,
            lease_token,
            exc,
            retryable=True,
        )

    if not result.success:
        return _finish_failure(
            job_id,
            lease_token,
            result.message or 'Provider menolak sinkronisasi availability.',
            retryable=result.retryable,
            remote_request_id=result.remote_request_id,
        )
    return _finish_success(job_id, lease_token, result.remote_request_id)
