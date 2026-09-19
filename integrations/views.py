from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.utils import timezone
import uuid

from core.services import operational_hotel_filter
from dashboard.decorators import hotel_required, manager_required
from integrations.forms import (
    DistributionConnectionForm,
    DistributionRoomTypeMappingForm,
    FakeReservationSimulationForm,
)
from integrations.adapters.fake import encode_fake_event
from integrations.contracts import (
    NormalizedGuest,
    NormalizedReservationEvent,
    NormalizedReservationItem,
    ReservationEventType,
)
from integrations.models import (
    DistributionConnection,
    DistributionRoomTypeMapping,
    ExternalReservation,
    InboundEvent,
    IntegrationAuditLog,
    OutboundSyncJob,
)
from integrations.services import (
    enqueue_availability_reconciliation,
    ingest_inbound_payload,
    requeue_inbound_event,
    requeue_outbound_job,
    record_integration_audit,
)
from integrations.adapters.base import InboundAuthenticationError, InboundPayloadError
from integrations.services.inbound import IdempotencyConflictError, InboundIntegrationError
from integrations.services.outbound import OutboundIntegrationError


def _hotel(request):
    return request.user.employee.hotel


def _connection(request, pk):
    return get_object_or_404(
        DistributionConnection.objects.select_related('hotel'),
        pk=pk,
        hotel=_hotel(request),
    )


@csrf_exempt
@require_POST
def inbound_webhook(request, webhook_public_id):
    """Durably accept a provider event without processing a booking in-request."""
    max_body_bytes = getattr(settings, 'DISTRIBUTION_WEBHOOK_MAX_BODY_BYTES', 1024 * 1024)
    if len(request.body) > max_body_bytes:
        return JsonResponse({'status': 'payload_too_large'}, status=413)

    connection = DistributionConnection.objects.select_related('hotel').filter(
        webhook_public_id=webhook_public_id,
        is_active=True,
    ).filter(operational_hotel_filter(prefix='hotel__')).first()
    if connection is None:
        return JsonResponse({'status': 'not_found'}, status=404)
    try:
        ingestion = ingest_inbound_payload(
            connection=connection,
            payload=request.body,
            headers=request.headers,
        )
    except InboundAuthenticationError:
        return JsonResponse({'status': 'unauthorized'}, status=401)
    except InboundPayloadError:
        return JsonResponse({'status': 'invalid_payload'}, status=400)
    except IdempotencyConflictError:
        return JsonResponse({'status': 'idempotency_conflict'}, status=409)
    except InboundIntegrationError:
        return JsonResponse({'status': 'temporarily_unavailable'}, status=503)

    response = JsonResponse(
        {'status': 'accepted' if ingestion.created else 'duplicate'},
        status=202 if ingestion.created else 200,
    )
    response['Cache-Control'] = 'no-store'
    return response


@login_required
@hotel_required
@manager_required
def connection_list(request):
    connections = DistributionConnection.objects.filter(
        hotel=_hotel(request)
    ).annotate(
        mapping_count=Count('room_type_mappings', distinct=True),
        attention_count=Count(
            'external_reservations',
            filter=Q(
                external_reservations__sync_state=ExternalReservation.SyncState.REQUIRES_ATTENTION
            ),
            distinct=True,
        ),
        inbound_problem_count=Count(
            'inbound_events',
            filter=Q(inbound_events__status__in=(
                InboundEvent.Status.FAILED,
                InboundEvent.Status.BLOCKED,
            )),
            distinct=True,
        ),
        outbound_problem_count=Count(
            'outbound_sync_jobs',
            filter=Q(outbound_sync_jobs__status=OutboundSyncJob.Status.FAILED),
            distinct=True,
        ),
    )
    return render(request, 'integrations/connection_list.html', {
        'connections': connections,
    })


@login_required
@hotel_required
@manager_required
def connection_create(request):
    hotel = _hotel(request)
    form = DistributionConnectionForm(
        request.POST if request.method == 'POST' else None,
        hotel=hotel,
        initial={'provider_type': DistributionConnection.ProviderType.FAKE},
    )
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            connection = form.save()
            record_integration_audit(
                hotel=hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.CONNECTION_CREATED,
                target=connection,
                summary='Koneksi distribusi dibuat.',
                metadata={'provider_type': connection.provider_type},
            )
        messages.success(request, 'Koneksi distribusi berhasil dibuat.')
        return redirect('integrations:connection_detail', pk=connection.pk)
    return render(request, 'integrations/connection_form.html', {
        'form': form,
        'action': 'Tambah',
    })


@login_required
@hotel_required
@manager_required
def connection_edit(request, pk):
    connection = _connection(request, pk)
    form = DistributionConnectionForm(
        request.POST if request.method == 'POST' else None,
        instance=connection,
        hotel=connection.hotel,
    )
    if request.method == 'POST' and form.is_valid():
        changed_fields = tuple(form.changed_data)
        with transaction.atomic():
            form.save()
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.CONNECTION_UPDATED,
                target=connection,
                summary='Konfigurasi koneksi distribusi diperbarui.',
                metadata={'changed_fields': changed_fields},
            )
        messages.success(request, 'Koneksi distribusi berhasil diperbarui.')
        return redirect('integrations:connection_detail', pk=connection.pk)
    return render(request, 'integrations/connection_form.html', {
        'form': form,
        'connection': connection,
        'action': 'Edit',
    })


@login_required
@hotel_required
@manager_required
def connection_detail(request, pk):
    connection = _connection(request, pk)
    return render(request, 'integrations/connection_detail.html', {
        'connection': connection,
        'mappings': connection.room_type_mappings.select_related(
            'room_category'
        ).order_by('room_category__name'),
        'external_reservations': connection.external_reservations.select_related(
            'booking', 'booking__guest'
        )[:20],
        'inbound_events': connection.inbound_events.order_by('-received_at')[:20],
        'outbound_jobs': connection.outbound_sync_jobs.select_related(
            'room_category'
        ).order_by('-created_at')[:20],
        'audit_logs': connection.audit_logs.select_related('actor')[:20],
    })


@login_required
@hotel_required
@manager_required
def mapping_create(request, connection_pk):
    connection = _connection(request, connection_pk)
    form = DistributionRoomTypeMappingForm(
        request.POST if request.method == 'POST' else None,
        connection=connection,
    )
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            mapping = form.save()
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.MAPPING_CREATED,
                target=mapping,
                summary='Room type mapping dibuat.',
                metadata={'room_category_id': mapping.room_category_id},
            )
        messages.success(request, 'Mapping room type berhasil ditambahkan.')
        return redirect('integrations:connection_detail', pk=connection.pk)
    return render(request, 'integrations/mapping_form.html', {
        'form': form,
        'connection': connection,
        'action': 'Tambah',
    })


@login_required
@hotel_required
@manager_required
def mapping_edit(request, connection_pk, pk):
    connection = _connection(request, connection_pk)
    mapping = get_object_or_404(
        DistributionRoomTypeMapping,
        pk=pk,
        connection=connection,
    )
    form = DistributionRoomTypeMappingForm(
        request.POST if request.method == 'POST' else None,
        instance=mapping,
        connection=connection,
    )
    if request.method == 'POST' and form.is_valid():
        changed_fields = tuple(form.changed_data)
        with transaction.atomic():
            form.save()
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.MAPPING_UPDATED,
                target=mapping,
                summary='Room type mapping diperbarui.',
                metadata={'changed_fields': changed_fields},
            )
        messages.success(request, 'Mapping room type berhasil diperbarui.')
        return redirect('integrations:connection_detail', pk=connection.pk)
    return render(request, 'integrations/mapping_form.html', {
        'form': form,
        'connection': connection,
        'mapping': mapping,
        'action': 'Edit',
    })


@login_required
@hotel_required
@manager_required
@require_POST
def retry_inbound(request, connection_pk, pk):
    connection = _connection(request, connection_pk)
    try:
        with transaction.atomic():
            event = requeue_inbound_event(connection=connection, event_id=pk)
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.INBOUND_REQUEUED,
                target=event,
                summary='Inbound event dijadwalkan ulang.',
            )
    except (InboundEvent.DoesNotExist, InboundIntegrationError):
        messages.error(request, 'Event tidak ditemukan atau tidak dapat dijadwalkan ulang.')
    else:
        messages.success(request, 'Event inbound dijadwalkan ulang untuk worker.')
    return redirect('integrations:connection_detail', pk=connection.pk)


@login_required
@hotel_required
@manager_required
@require_POST
def retry_outbound(request, connection_pk, pk):
    connection = _connection(request, connection_pk)
    try:
        with transaction.atomic():
            job = requeue_outbound_job(connection=connection, job_id=pk)
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.OUTBOUND_REQUEUED,
                target=job,
                summary='Outbound sync job dijadwalkan ulang.',
            )
    except (OutboundSyncJob.DoesNotExist, OutboundIntegrationError):
        messages.error(request, 'Job tidak ditemukan atau tidak dapat dijadwalkan ulang.')
    else:
        messages.success(request, 'Outbound job dijadwalkan ulang untuk worker.')
    return redirect('integrations:connection_detail', pk=connection.pk)


@login_required
@hotel_required
@manager_required
@require_POST
def reconcile_availability(request, connection_pk):
    connection = _connection(request, connection_pk)
    try:
        with transaction.atomic():
            result = enqueue_availability_reconciliation(connection=connection)
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.RECONCILIATION_ENQUEUED,
                target=connection,
                summary='Availability reconciliation dijadwalkan.',
                metadata={'job_count': len({job.id for job in result.jobs})},
            )
    except OutboundIntegrationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f'{len({job.id for job in result.jobs})} job reconciliation dijadwalkan.',
        )
    return redirect('integrations:connection_detail', pk=connection.pk)


@login_required
@hotel_required
@manager_required
def simulate_fake_reservation(request, connection_pk):
    connection = _connection(request, connection_pk)
    if connection.provider_code != 'fake':
        messages.error(request, 'Simulator hanya tersedia untuk Fake Provider.')
        return redirect('integrations:connection_detail', pk=connection.pk)
    if not connection.is_active:
        messages.error(request, 'Aktifkan koneksi sebelum memakai simulator.')
        return redirect('integrations:connection_detail', pk=connection.pk)
    form = FakeReservationSimulationForm(
        request.POST if request.method == 'POST' else None,
        connection=connection,
    )
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        event_type = ReservationEventType(data['event_type'])
        has_snapshot = event_type != ReservationEventType.CANCELED
        event_key = f'fake-ui-{uuid.uuid4()}'
        event = NormalizedReservationEvent(
            idempotency_key=event_key,
            external_event_id=event_key,
            external_reservation_id=data['external_reservation_id'],
            event_type=event_type,
            remote_status=(
                'CANCELED' if event_type == ReservationEventType.CANCELED else 'CONFIRMED'
            ),
            remote_revision=data['remote_revision'],
            occurred_at=timezone.now(),
            check_in_date=data.get('check_in_date') if has_snapshot else None,
            check_out_date=data.get('check_out_date') if has_snapshot else None,
            guest=(
                NormalizedGuest(first_name=data['guest_first_name'])
                if has_snapshot else None
            ),
            items=(
                NormalizedReservationItem(
                    external_item_id=f"{data['external_reservation_id']}-room-1",
                    external_room_type_id=data['external_room_type_id'],
                    price_per_night=data['price_per_night'],
                    guest_name=data['guest_first_name'],
                ),
            ) if has_snapshot else (),
            total_amount=data.get('total_amount') if has_snapshot else None,
            upstream_channel='Fake Simulator',
        )
        with transaction.atomic():
            ingestion = ingest_inbound_payload(
                connection=connection,
                payload=encode_fake_event(event),
                headers={'X-Fake-Signature': 'fake-signature'},
            )
            record_integration_audit(
                hotel=connection.hotel,
                connection=connection,
                actor=request.user,
                action=IntegrationAuditLog.Action.FAKE_EVENT_INGESTED,
                target=ingestion.event,
                summary='Fake reservation event disimpan.',
                metadata={'event_type': event_type.value},
            )
        messages.success(
            request,
            'Fake inbound event disimpan dan menunggu inbound worker.',
        )
        return redirect('integrations:connection_detail', pk=connection.pk)
    return render(request, 'integrations/fake_simulation_form.html', {
        'connection': connection,
        'form': form,
    })
