"""Authentication views that keep flash messages scoped to one signed-in identity."""

from django.contrib import messages
from django.contrib.auth import views as auth_views


def discard_pending_messages(request):
    """Consume queued flash messages before a session changes identity."""
    storage = messages.get_messages(request)
    list(storage)
    storage.used = True


class ScopedLoginView(auth_views.LoginView):
    def form_valid(self, form):
        discard_pending_messages(self.request)
        return super().form_valid(form)


class ScopedLogoutView(auth_views.LogoutView):
    def post(self, request, *args, **kwargs):
        discard_pending_messages(request)
        return super().post(request, *args, **kwargs)
