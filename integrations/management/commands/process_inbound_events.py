from django.core.management.base import BaseCommand, CommandError

from integrations.management.feature import require_distribution_integrations
from integrations.services.inbound import (
    eligible_inbound_events,
    process_inbound_event,
)


class Command(BaseCommand):
    help = 'Process pending/retryable distribution inbound events.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument(
            '--include-blocked',
            action='store_true',
            help='Retry blocked events after an operator fixes their mapping/lifecycle issue.',
        )

    def handle(self, *args, **options):
        require_distribution_integrations()
        limit = options['limit']
        if limit < 1:
            raise CommandError('--limit minimal 1.')
        event_ids = list(eligible_inbound_events(
            include_blocked=options['include_blocked']
        ).values_list('id', flat=True)[:limit])
        statuses = {}
        for event_id in event_ids:
            event = process_inbound_event(event_id)
            statuses[event.status] = statuses.get(event.status, 0) + 1
        summary = ', '.join(
            f'{status.lower()}={count}' for status, count in sorted(statuses.items())
        ) or 'tidak ada event'
        self.stdout.write(f'Processed {len(event_ids)} event(s): {summary}.')
