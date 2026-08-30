from datetime import timedelta

from django.utils import timezone


def operational_date(moment=None, cutoff_hour=12):
    """Return the shared hotel operational date for the configured cutoff."""
    current_time = timezone.localtime(moment) if moment else timezone.localtime()
    if current_time.hour < cutoff_hour:
        return current_time.date() - timedelta(days=1)
    return current_time.date()
