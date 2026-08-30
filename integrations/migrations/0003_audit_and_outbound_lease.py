import django.core.serializers.json
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


def release_legacy_processing_jobs(apps, schema_editor):
    OutboundSyncJob = apps.get_model('integrations', 'OutboundSyncJob')
    OutboundSyncJob.objects.filter(status='PROCESSING').update(
        status='FAILED',
        next_attempt_at=timezone.now(),
        last_error='Job dilepas saat upgrade lease worker.',
    )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0002_employee_role'),
        ('integrations', '0002_distribution_terminology'),
        ('rooms', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='IntegrationAuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('CONNECTION_CREATED', 'Connection created'), ('CONNECTION_UPDATED', 'Connection updated'), ('MAPPING_CREATED', 'Mapping created'), ('MAPPING_UPDATED', 'Mapping updated'), ('INBOUND_REQUEUED', 'Inbound requeued'), ('OUTBOUND_REQUEUED', 'Outbound requeued'), ('RECONCILIATION_ENQUEUED', 'Reconciliation enqueued'), ('FAKE_EVENT_INGESTED', 'Fake event ingested')], max_length=40)),
                ('target_type', models.CharField(blank=True, max_length=50)),
                ('target_id', models.CharField(blank=True, max_length=100)),
                ('summary', models.CharField(max_length=255)),
                ('metadata', models.JSONField(blank=True, default=dict, encoder=django.core.serializers.json.DjangoJSONEncoder)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='integration_audit_logs', to=settings.AUTH_USER_MODEL)),
                ('connection', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to='integrations.distributionconnection')),
                ('hotel', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='integration_audit_logs', to='core.hotel')),
            ],
            options={'ordering': ('-created_at',)},
        ),
        migrations.AddField(
            model_name='outboundsyncjob',
            name='last_attempt_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='outboundsyncjob',
            name='lease_token',
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='outboundsyncjob',
            name='processing_started_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='outboundsyncjob',
            name='remote_request_id',
            field=models.CharField(blank=True, max_length=150),
        ),
        migrations.RunPython(release_legacy_processing_jobs, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='outboundsyncjob',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ('lease_token__isnull', False),
                        ('processing_started_at__isnull', False),
                        ('status', 'PROCESSING'),
                    ),
                    models.Q(
                        models.Q(('status', 'PROCESSING'), _negated=True),
                        ('lease_token__isnull', True),
                        ('processing_started_at__isnull', True),
                    ),
                    _connector='OR',
                ),
                name='outbound_processing_has_lease',
            ),
        ),
        migrations.AddIndex(
            model_name='integrationauditlog',
            index=models.Index(fields=['hotel', 'created_at'], name='int_audit_hotel_idx'),
        ),
        migrations.AddIndex(
            model_name='integrationauditlog',
            index=models.Index(fields=['connection', 'created_at'], name='int_audit_connection_idx'),
        ),
    ]
