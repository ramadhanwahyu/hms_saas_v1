from django.core.exceptions import ValidationError

from integrations.models import IntegrationAuditLog


def record_integration_audit(
    *,
    hotel,
    actor,
    action,
    summary,
    connection=None,
    target=None,
    metadata=None,
):
    """Persist a tenant-scoped audit record without provider payload or guest PII."""
    if connection is not None and connection.hotel_id != hotel.id:
        raise ValidationError('Koneksi audit tidak berasal dari hotel yang sama.')
    if actor is not None and hasattr(actor, 'employee'):
        if actor.employee.hotel_id != hotel.id:
            raise ValidationError('Aktor audit tidak berasal dari hotel yang sama.')
    return IntegrationAuditLog.objects.create(
        hotel=hotel,
        connection=connection,
        actor=actor,
        action=action,
        target_type=type(target).__name__ if target is not None else '',
        target_id=str(target.pk) if target is not None else '',
        summary=summary,
        metadata=metadata or {},
    )
