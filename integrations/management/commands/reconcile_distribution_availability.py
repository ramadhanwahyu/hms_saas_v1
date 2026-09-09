from django.core.management.base import BaseCommand, CommandError

from core.services import operational_hotel_filter
from integrations.management.feature import require_distribution_integrations
from integrations.models import DistributionConnection
from integrations.services.outbound import enqueue_availability_reconciliation


class Command(BaseCommand):
    help = 'Enqueue a full availability horizon for active distribution connections.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--connection-id',
            type=int,
            help='Only reconcile one DistributionConnection ID.',
        )

    def handle(self, *args, **options):
        require_distribution_integrations()
        connections = DistributionConnection.objects.filter(
            is_active=True,
        ).filter(operational_hotel_filter(prefix='hotel__')).select_related('hotel')
        connection_id = options.get('connection_id')
        if connection_id is not None:
            connections = connections.filter(id=connection_id)
            if not connections.exists():
                raise CommandError('Koneksi aktif tidak ditemukan.')

        connection_count = 0
        job_ids = set()
        for connection in connections:
            result = enqueue_availability_reconciliation(connection=connection)
            connection_count += 1
            job_ids.update(job.id for job in result.jobs)
        self.stdout.write(
            f'Enqueued {len(job_ids)} reconciliation job(s) '
            f'for {connection_count} connection(s).'
        )
