"""Internal readiness probe. Application port must remain private to the proxy network."""
import os
import sys
import urllib.request


def main():
    host = os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',')[0].strip()
    if not host:
        return 1
    request = urllib.request.Request(
        'http://127.0.0.1:8000/health/ready/',
        headers={'Host': host, 'X-Forwarded-Proto': 'https'},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return 0 if response.status == 200 and response.read() == b'{"status": "ok"}' else 1
    except Exception:
        return 1


if __name__ == '__main__':
    sys.exit(main())
