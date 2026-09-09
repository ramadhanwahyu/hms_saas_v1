# dashboard/decorators.py
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect, render
from functools import wraps

from core.services import HotelAccessDenied, get_operational_hotel_for_user


def hotel_required(view_func):
    """Require an Employee-to-Hotel context for hotel operational views."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        try:
            get_operational_hotel_for_user(request.user)
        except HotelAccessDenied as exc:
            if hasattr(request.user, 'employee'):
                return render(request, 'dashboard/hotel_access_blocked.html', {
                    'hotel_access_message': str(exc),
                }, status=403)

            if request.user.is_superuser:
                messages.info(request, 'Akun platform tidak memiliki konteks hotel operasional.')
            else:
                messages.error(request, str(exc))
            return redirect('dashboard:dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view

def manager_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
            
        # Cek apakah user punya profil employee dan role-nya MANAGER
        if hasattr(request.user, 'employee') and request.user.employee.is_manager():
            return view_func(request, *args, **kwargs)
        
        raise PermissionDenied("Akses ditolak: Halaman ini hanya untuk Owner / Manager.")
    return _wrapped_view


def platform_admin_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if request.user.is_superuser and not hasattr(request.user, 'employee'):
            return view_func(request, *args, **kwargs)
        raise PermissionDenied('Akses ditolak: halaman ini hanya untuk administrator platform.')
    return _wrapped_view
