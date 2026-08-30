import uuid

from django.db import migrations, models


def populate_webhook_public_ids(apps, schema_editor):
    DistributionConnection = apps.get_model('integrations', 'DistributionConnection')
    for connection in DistributionConnection.objects.filter(
        webhook_public_id__isnull=True
    ).iterator():
        connection.webhook_public_id = uuid.uuid4()
        connection.save(update_fields=('webhook_public_id',))


class Migration(migrations.Migration):

    dependencies = [
        ('integrations', '0003_audit_and_outbound_lease'),
    ]

    operations = [
        migrations.AddField(
            model_name='distributionconnection',
            name='webhook_public_id',
            field=models.UUIDField(blank=True, editable=False, null=True, unique=True),
        ),
        migrations.RunPython(populate_webhook_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='distributionconnection',
            name='webhook_public_id',
            field=models.UUIDField(
                default=uuid.uuid4,
                editable=False,
                help_text='Identifier publik opaque untuk endpoint webhook provider.',
                unique=True,
            ),
        ),
    ]
