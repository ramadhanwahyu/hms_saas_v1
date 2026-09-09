from django.conf import settings
from django.core.management.base import CommandError


def require_distribution_integrations():
    if not settings.DISTRIBUTION_INTEGRATIONS_ENABLED:
        raise CommandError('Integrasi distribusi dinonaktifkan untuk rilis ini.')
