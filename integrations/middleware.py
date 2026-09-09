from django.conf import settings
from django.http import Http404


class DistributionFeatureMiddleware:
    """Close every distribution endpoint unless the release flag is enabled."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.path_info.startswith('/integrations/')
            and not settings.DISTRIBUTION_INTEGRATIONS_ENABLED
        ):
            raise Http404
        return self.get_response(request)
