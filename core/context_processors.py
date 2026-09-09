from core.services.hotel_access import HotelAccessDenied, get_operational_hotel_for_user
from django.conf import settings


def hotel_access(request):
    """Expose only a currently operational hotel to shared navigation templates."""
    if not request.user.is_authenticated:
        return {
            'operational_hotel': None,
            'hotel_access_denied': False,
            'distribution_integrations_enabled': settings.DISTRIBUTION_INTEGRATIONS_ENABLED,
        }
    try:
        access = get_operational_hotel_for_user(request.user)
    except HotelAccessDenied:
        return {
            'operational_hotel': None,
            'hotel_access_denied': hasattr(request.user, 'employee'),
            'distribution_integrations_enabled': settings.DISTRIBUTION_INTEGRATIONS_ENABLED,
        }
    return {
        'operational_hotel': access.hotel,
        'hotel_access_denied': False,
        'distribution_integrations_enabled': settings.DISTRIBUTION_INTEGRATIONS_ENABLED,
    }
