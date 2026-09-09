"""Tenant-free probes and request telemetry; never serialize request data."""
import json
import logging
import time
import traceback
import uuid
from datetime import datetime, timezone

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http import JsonResponse, HttpResponseNotAllowed


logger = logging.getLogger('hms.requests')


class SafeJsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            'time': datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            # Arbitrary messages/arguments can contain SQL, credentials or guest data.
            'event': getattr(record, 'event_code', 'application_log'),
        }
        for key in ('request_id', 'route', 'status', 'duration_ms'):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        request = getattr(record, 'request', None)
        if request is not None and hasattr(request, 'request_id'):
            payload['request_id'] = request.request_id
        if record.exc_info:
            payload['exception_type'] = record.exc_info[0].__name__
            payload['frames'] = [
                {'file': frame.filename.replace('\\', '/').split('/')[-1],
                 'function': frame.name, 'line': frame.lineno}
                for frame in traceback.extract_tb(record.exc_info[2])
            ]
        return json.dumps(payload, ensure_ascii=True)


class OperationsMiddleware:
    """Run before auth/session middleware so probes survive database outages."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.request_id = uuid.uuid4().hex
        started = time.monotonic()
        if request.path_info in {'/health/live/', '/health/ready/'}:
            # Validate Host even though probes bypass Django's common middleware.
            request.get_host()
            if request.method not in {'GET', 'HEAD'}:
                response = HttpResponseNotAllowed(['GET', 'HEAD'])
            else:
                ready = True
                if request.path_info == '/health/ready/':
                    try:
                        with connection.cursor() as cursor:
                            cursor.execute('SELECT 1')
                            cursor.fetchone()
                        executor = MigrationExecutor(connection)
                        ready = not executor.migration_plan(executor.loader.graph.leaf_nodes())
                    except Exception:
                        ready = False
                response = JsonResponse(
                    {'status': 'ok' if ready else 'unavailable'},
                    status=200 if ready else 503,
                )
            response['Cache-Control'] = 'no-store'
        else:
            response = self.get_response(request)
        response['X-Request-ID'] = request.request_id
        match = getattr(request, 'resolver_match', None)
        logger.log(logging.ERROR if response.status_code >= 500 else logging.INFO,
                   'request_completed', extra={
                       'event_code': 'request_completed',
                       'request_id': request.request_id,
                       'route': match.view_name if match else 'unresolved_or_probe',
                       'status': response.status_code,
                       'duration_ms': round((time.monotonic() - started) * 1000, 2),
                   })
        return response
