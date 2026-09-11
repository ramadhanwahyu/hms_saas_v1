"""Read-only smoke checks for the production-like Phase 6A web container."""
import os
import urllib.error
import urllib.request


def main():
    host = os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',')[0].strip()
    if not host:
        raise SystemExit('FAIL: DJANGO_ALLOWED_HOSTS is empty')

    checks = {
        '/health/live/': 200,
        '/health/ready/': 200,
        '/login/': 200,
        '/integrations/': 404,
        '/admin/': 404,
    }
    for path, expected in checks.items():
        request = urllib.request.Request(
            'http://127.0.0.1:8000' + path,
            headers={'Host': host, 'X-Forwarded-Proto': 'https'},
        )
        try:
            response = urllib.request.urlopen(request, timeout=15)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            if response.status != expected:
                raise SystemExit(f'FAIL {path}: {response.status}, expected {expected}')
            if path.startswith('/health/') and response.read() != b'{"status": "ok"}':
                raise SystemExit(f'FAIL {path}: unexpected probe body')
            if path == '/login/' and not response.headers.get('Strict-Transport-Security'):
                raise SystemExit('FAIL /login/: HSTS header missing')
        print(f'PASS {path}: {expected}')


if __name__ == '__main__':
    main()
