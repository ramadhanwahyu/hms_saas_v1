"""Read-only checks against the HTTPS release; no login or guest data required."""
import argparse
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('base_url')
    args = parser.parse_args()
    base = args.base_url.rstrip('/')
    parsed = urlsplit(base)
    if parsed.scheme != 'https' or parsed.username or parsed.query or parsed.fragment:
        parser.error('Gunakan URL HTTPS tanpa kredensial, query, atau fragment.')
    checks = {'/health/live/': 200, '/health/ready/': 200,
              '/login/': 200, '/integrations/': 404, '/admin/': 404,
              '/static/css/ui-refinements.css': 200}
    for path, expected in checks.items():
        try:
            response = urllib.request.urlopen(base + path, timeout=15)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            if response.status != expected:
                raise SystemExit(f'FAIL {path}: {response.status}, expected {expected}')
            if path.startswith('/health/') and response.read() != b'{"status": "ok"}':
                raise SystemExit(f'FAIL {path}: unexpected probe body')
            if path == '/login/' and not response.headers.get('Strict-Transport-Security'):
                raise SystemExit('FAIL: HSTS header missing')
        print(f'PASS {path}: {expected}')


if __name__ == '__main__':
    main()
