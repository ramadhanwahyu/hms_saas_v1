import signal
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from integrations.management.feature import require_distribution_integrations
from integrations.services.worker import (
    DistributionWorkerError,
    run_distribution_worker_cycle,
)


class Command(BaseCommand):
    help = (
        'Run the continuous distribution worker for inbound events and outbound sync jobs.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Process one bounded cycle then exit.')
        parser.add_argument('--poll-seconds', type=float)
        parser.add_argument('--inbound-limit', type=int)
        parser.add_argument('--outbound-limit', type=int)

    def handle(self, *args, **options):
        require_distribution_integrations()
        poll_seconds = options['poll_seconds']
        if poll_seconds is None:
            poll_seconds = getattr(settings, 'DISTRIBUTION_WORKER_POLL_SECONDS', 2)
        inbound_limit = options['inbound_limit']
        if inbound_limit is None:
            inbound_limit = getattr(settings, 'DISTRIBUTION_WORKER_INBOUND_BATCH_SIZE', 100)
        outbound_limit = options['outbound_limit']
        if outbound_limit is None:
            outbound_limit = getattr(settings, 'DISTRIBUTION_WORKER_OUTBOUND_BATCH_SIZE', 100)

        if poll_seconds <= 0:
            raise CommandError('--poll-seconds harus lebih besar dari nol.')
        if inbound_limit < 1 or outbound_limit < 1:
            raise CommandError('Batas batch inbound dan outbound minimal satu.')

        stop_requested = False

        def request_stop(signum, frame):
            nonlocal stop_requested
            stop_requested = True
            self.stdout.write('Penghentian worker diminta; menyelesaikan siklus saat ini.')

        previous_sigint = signal.signal(signal.SIGINT, request_stop)
        previous_sigterm = signal.signal(signal.SIGTERM, request_stop)
        try:
            while not stop_requested:
                try:
                    result = run_distribution_worker_cycle(
                        inbound_limit=inbound_limit,
                        outbound_limit=outbound_limit,
                    )
                except DistributionWorkerError as exc:
                    raise CommandError(str(exc)) from exc

                if result.did_work:
                    self.stdout.write(
                        'Worker cycle: '
                        f'inbound={result.inbound_count}, '
                        f'outbound={result.outbound_count}, '
                        f'recovered_outbound={result.recovered_outbound_count}.'
                    )
                if options['once']:
                    break
                time.sleep(poll_seconds)
        finally:
            signal.signal(signal.SIGINT, previous_sigint)
            signal.signal(signal.SIGTERM, previous_sigterm)
