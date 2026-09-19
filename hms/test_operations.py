import json
import logging
from io import StringIO
from unittest.mock import patch

from django.db import OperationalError
from django.test import SimpleTestCase, TestCase
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.mail.backends.smtp import EmailBackend

from hms.email_backends import DisabledEmailBackend

from hms.operations import SafeJsonFormatter


class ProbeTests(TestCase):
    def test_readiness_checks_migrated_database(self):
        response = self.client.get('/health/ready/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_missing_migration_is_not_ready(self):
        with patch('hms.operations.MigrationExecutor') as executor:
            executor.return_value.migration_plan.return_value = [('pending', False)]
            self.assertEqual(self.client.get('/health/ready/').status_code, 503)


class ProbeIsolationTests(SimpleTestCase):
    def test_liveness_never_queries_database_even_with_session_cookie(self):
        self.client.cookies['sessionid'] = 'expired-or-unavailable'
        self.assertEqual(self.client.get('/health/live/').status_code, 200)

    def test_database_failure_is_generic_and_not_cached(self):
        with patch('hms.operations.connection') as database:
            database.cursor.side_effect = OperationalError('secret-password')
            response = self.client.get('/health/ready/')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'unavailable'})
        self.assertNotContains(response, 'secret-password', status_code=503)

    def test_probes_reject_mutations(self):
        for endpoint in ('live', 'ready'):
            self.assertEqual(self.client.post(f'/health/{endpoint}/').status_code, 405)

    def test_request_id_cannot_be_supplied_by_client(self):
        response = self.client.get('/health/live/', HTTP_X_REQUEST_ID='untrusted')
        self.assertRegex(response['X-Request-ID'], r'^[a-f0-9]{32}$')

    def test_logs_omit_personal_data_and_exception_message(self):
        try:
            raise ValueError('guest identity 123456 secret-password')
        except ValueError:
            import sys
            record = logging.LogRecord('django.request', 40, __file__, 1,
                                       'guest %s', ('personal-data',), sys.exc_info())
        rendered = SafeJsonFormatter().format(record)
        self.assertEqual(json.loads(rendered)['exception_type'], 'ValueError')
        for private_value in ('123456', 'secret-password', 'personal-data'):
            self.assertNotIn(private_value, rendered)


class SMTPCheckTests(SimpleTestCase):
    def test_disabled_smtp_is_reported_as_skipped(self):
        with patch('core.management.commands.check_smtp.mailers') as mailers:
            mailers.default = DisabledEmailBackend()
            output = StringIO()
            call_command('check_smtp', stdout=output)
        self.assertIn('SMTP belum diaktifkan', output.getvalue())

    def test_disabled_backend_rejects_accidental_delivery(self):
        backend = DisabledEmailBackend()
        with self.assertRaisesMessage(RuntimeError, 'Pengiriman email belum diaktifkan'):
            backend.send_messages([object()])
        self.assertEqual(backend.send_messages([]), 0)

    def test_console_backend_does_not_report_success(self):
        with self.assertRaises(CommandError):
            call_command('check_smtp')

    def test_smtp_check_opens_and_closes_without_sending(self):
        from unittest.mock import MagicMock
        backend = MagicMock(spec=EmailBackend)
        with patch('core.management.commands.check_smtp.mailers') as mailers:
            mailers.default = backend
            call_command('check_smtp')
        backend.open.assert_called_once()
        backend.close.assert_called_once()
        backend.send_messages.assert_not_called()

    def test_smtp_failure_hides_credentials(self):
        from unittest.mock import MagicMock
        backend = MagicMock(spec=EmailBackend)
        backend.open.side_effect = RuntimeError('smtp-password')
        with patch('core.management.commands.check_smtp.mailers') as mailers:
            mailers.default = backend
            with self.assertRaises(CommandError) as caught:
                call_command('check_smtp')
        self.assertNotIn('smtp-password', str(caught.exception))
        backend.close.assert_called_once()
