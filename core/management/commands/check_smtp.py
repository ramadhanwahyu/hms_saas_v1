from django.core.mail import mailers
from django.core.mail.backends.dummy import EmailBackend as DummyEmailBackend
from django.core.mail.backends.smtp import EmailBackend
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Verify SMTP connection/authentication without sending email.'

    def handle(self, *args, **options):
        try:
            backend = mailers.default
            if isinstance(backend, DummyEmailBackend):
                self.stdout.write(self.style.WARNING(
                    'SMTP belum diaktifkan; pemeriksaan koneksi dilewati untuk rilis pertama.'
                ))
                return
            if not isinstance(backend, EmailBackend):
                raise CommandError('Pemeriksaan memerlukan backend SMTP produksi.')
            try:
                backend.open()
            finally:
                backend.close()
        except CommandError:
            raise
        except Exception:
            raise CommandError('Koneksi SMTP gagal; periksa host, TLS, dan kredensial.') from None
        self.stdout.write(self.style.SUCCESS('Koneksi dan autentikasi SMTP berhasil; tidak ada email dikirim.'))
