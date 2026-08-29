# dashboard/decorators.py
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.shortcuts import redirect
from functools import wraps


def hotel_required(view_func):
    """Require an Employee-to-Hotel context for hotel operational views."""
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return view_func(request, *args, **kwargs)
        if hasattr(request.user, 'employee'):
            return view_func(request, *args, **kwargs)

        if request.user.is_superuser:
            messages.info(request, 'Hubungkan akun ini ke hotel melalui Django Admin sebelum membuka halaman operasional.')
        else:
            messages.error(request, 'Akun Anda belum terhubung ke hotel. Hubungi manager hotel Anda.')
        return redirect('dashboard:dashboard')
    return _wrapped_view

def manager_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return view_func(request, *args, **kwargs)
            
        # Cek apakah user punya profil employee dan role-nya MANAGER
        if hasattr(request.user, 'employee') and request.user.employee.is_manager():
            return view_func(request, *args, **kwargs)
        
        raise PermissionDenied("Akses ditolak: Halaman ini hanya untuk Owner / Manager.")
    return _wrapped_view
