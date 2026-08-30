from django.db import migrations, models
import django.db.models.deletion


def classify_fake_connections(apps, schema_editor):
    DistributionConnection = apps.get_model('integrations', 'DistributionConnection')
    DistributionConnection.objects.filter(provider_code='fake').update(
        provider_type='FAKE'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('integrations', '0001_initial'),
    ]

    operations = [
        migrations.RenameModel(
            old_name='ChannelConnection',
            new_name='DistributionConnection',
        ),
        migrations.RenameModel(
            old_name='ChannelRoomTypeMapping',
            new_name='DistributionRoomTypeMapping',
        ),
        migrations.AddField(
            model_name='distributionconnection',
            name='provider_type',
            field=models.CharField(
                choices=[
                    ('CHANNEL_MANAGER', 'Channel manager'),
                    ('OTA_DIRECT', 'OTA langsung'),
                    ('OTHER', 'Sistem distribusi lain'),
                    ('FAKE', 'Fake / Pengujian'),
                ],
                default='OTHER',
                max_length=30,
            ),
        ),
        migrations.AlterField(
            model_name='distributionconnection',
            name='hotel',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='distribution_connections',
                to='core.hotel',
            ),
        ),
        migrations.AlterField(
            model_name='distributionroomtypemapping',
            name='room_category',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='distribution_room_type_mappings',
                to='rooms.roomcategory',
            ),
        ),
        migrations.AlterModelOptions(
            name='distributionconnection',
            options={
                'ordering': ('hotel_id', 'provider_code', 'external_property_id'),
                'verbose_name': 'distribution connection',
                'verbose_name_plural': 'distribution connections',
            },
        ),
        migrations.AlterModelOptions(
            name='distributionroomtypemapping',
            options={
                'ordering': ('connection_id', 'room_category__name'),
                'verbose_name': 'distribution room type mapping',
                'verbose_name_plural': 'distribution room type mappings',
            },
        ),
        migrations.RunPython(classify_fake_connections, migrations.RunPython.noop),
    ]
