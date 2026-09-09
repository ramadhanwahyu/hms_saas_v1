from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse

from core.models import Employee


class TemporaryPasswordChangeMiddleware:
    """Keep users with a temporary password in the password-change flow."""

    allowed_url_names = {'dashboard:temporary_password_change', 'logout'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if not user.is_authenticated:
            return None
        try:
            employee = user.employee
        except Employee.DoesNotExist:
            return None
        if not employee.must_change_password:
            return None
        try:
            url_name = resolve(request.path_info).view_name
        except Resolver404:
            return None
        if url_name in self.allowed_url_names:
            return None
        return redirect(reverse('dashboard:temporary_password_change'))
