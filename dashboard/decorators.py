# dashboard/decorators.py
from django.core.exceptions import PermissionDenied
from functools import wraps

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