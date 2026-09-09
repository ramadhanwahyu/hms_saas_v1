import json

from django.core.management.base import BaseCommand, CommandError

from integrations.management.feature import require_distribution_integrations
from integrations.services.health import get_distribution_health


class Command(BaseCommand):
    help = 'Check distribution worker liveness and actionable integration backlog.'

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', help='Emit machine-readable JSON.')
        parser.add_argument(
            '--warn-only',
            action='store_true',
            help='Report unhealthy state without returning a non-zero exit code.',
        )

    def handle(self, *args, **options):
        require_distribution_integrations()
        health = get_distribution_health()
        payload = health.as_dict()
        if options['json']:
            self.stdout.write(json.dumps(payload, sort_keys=True))
        elif health.healthy:
            self.stdout.write(self.style.SUCCESS('Distribution health: healthy.'))
        else:
            details = ', '.join(
                f'{key}={value}' for key, value in payload.items() if key != 'healthy'
            )
            self.stdout.write(self.style.WARNING(f'Distribution health: degraded ({details}).'))

        if not health.healthy and not options['warn_only']:
            raise CommandError('Distribution health is degraded.')
