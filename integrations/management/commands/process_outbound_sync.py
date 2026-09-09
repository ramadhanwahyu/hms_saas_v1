from django.core.management.base import BaseCommand, CommandError

from integrations.management.feature import require_distribution_integrations
from integrations.services.outbound import (
    eligible_outbound_jobs,
    process_outbound_job,
    recover_stale_outbound_jobs,
)


class Command(BaseCommand):
    help = 'Process pending/retryable distribution outbound sync jobs.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=100,
            help='Maximum number of jobs to process (default: 100).',
        )

    def handle(self, *args, **options):
        require_distribution_integrations()
        limit = options['limit']
        if limit < 1:
            raise CommandError('--limit minimal 1.')

        recovered = recover_stale_outbound_jobs()
        job_ids = list(eligible_outbound_jobs().values_list('id', flat=True)[:limit])
        succeeded = 0
        failed = 0
        for job_id in job_ids:
            job = process_outbound_job(job_id)
            if job.status == job.Status.SUCCEEDED:
                succeeded += 1
            elif job.status == job.Status.FAILED:
                failed += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Processed {len(job_ids)} job(s): '
                f'{succeeded} succeeded, {failed} failed; '
                f'{recovered} stale job(s) recovered.'
            )
        )
