import os

bind = '0.0.0.0:8000'
workers = int(os.environ.get('WEB_CONCURRENCY', '2'))
timeout = 60
graceful_timeout = 30
max_requests = 1000
max_requests_jitter = 100
# Django emits sanitized request records; raw request URLs must not enter access logs.
accesslog = None
errorlog = '-'
capture_output = True
