from django.core.mail.backends.base import BaseEmailBackend


class DisabledEmailBackend(BaseEmailBackend):
    """Reject accidental delivery while email is intentionally unavailable."""

    def send_messages(self, email_messages):
        if email_messages:
            raise RuntimeError('Pengiriman email belum diaktifkan pada deployment ini.')
        return 0
