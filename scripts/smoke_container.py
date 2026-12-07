"""Read-only startup check for an isolated, empty SeedHarbor installation."""
import http.cookiejar
from html.parser import HTMLParser
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {'script', 'link', 'img', 'use'}:
            value = attrs.get('src') or attrs.get('href')
            if value and value.startswith('/static/'):
                self.paths.add(value.split('#', 1)[0])


def check_application(base, password=None, *, timeout=60, expect_empty=True):
    # Never send a test password to a remote service, even via HTTP redirects/proxies.
    parsed = urllib.parse.urlsplit(base)
    if (parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}
            or parsed.username or parsed.password or parsed.path not in {'', '/'}
            or parsed.query or parsed.fragment):
        raise ValueError('Smoke tests require an isolated loopback HTTP instance')

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    base = base.rstrip('/')

    def request(path, *, status=200, headers=None, body=None):
        encoded = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=encoded,
            headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            response = opener.open(req, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            if response.status != status:
                raise AssertionError(f'{path}: expected HTTP {status}, got {response.status}')
            return response.read(), response.headers

    deadline = time.monotonic() + timeout
    while True:
        try:
            body, _ = request('/healthz')
            if json.loads(body) != {'status': 'ok'}:
                raise AssertionError('Invalid health response')
            break
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise RuntimeError('Application did not become healthy') from None
            time.sleep(.25)

    if password is not None:
        request('/api/bootstrap', status=401)
        _, redirect = request('/', status=303)
        if redirect.get('Location') != '/login':
            raise AssertionError('Unauthenticated page did not redirect to login')
        request('/auth/login', body={'password': 'deliberately-wrong'}, status=401)
        body, headers = request('/auth/login', body={'password': password})
        cookie = headers.get('Set-Cookie', '')
        if not json.loads(body)['ok'] or 'HttpOnly' not in cookie or 'SameSite=strict' not in cookie:
            raise AssertionError('Login or session cookie protection failed')
    body, _ = request('/api/bootstrap')
    data = json.loads(body)
    mode = 'password' if password is not None else 'local'
    if data['access']['mode'] != mode or not data['token']:
        raise AssertionError('Unexpected access mode or missing local request token')
    if expect_empty:
        if data['has_snapshot'] or any(data['connection'].get(k) for k in
                ('qb_url', 'transmission_url', 'ssh_host', 'ssh_username', 'qb_username', 'transmission_username')):
            raise AssertionError('Install unexpectedly contains connection settings or snapshots')
    headers = {'X-Local-Token': data['token']}
    request('/api/history', status=403)
    request('/api/bootstrap', headers={'Origin': 'https://invalid.example'}, status=403)
    request('/api/bootstrap', headers={'Host': 'invalid.example'}, status=403)
    for path in ('/api/data', '/api/history', '/api/storage', '/api/disk/tree'):
        body, _ = request(path, headers=headers)
        value = json.loads(body)
        if expect_empty:
            expected = {'/api/data': value is None, '/api/history': value == [],
                '/api/storage': not (value or {}).get('volumes') if isinstance(value, dict) else False,
                '/api/disk/tree': not value.get('scanned') and not value.get('tiles') if isinstance(value, dict) else False}
            if not expected[path]:
                raise AssertionError(f'{path}: new installation is not empty')
    assets = Assets()
    for page in ('/', '/static/help.html'):
        body, response_headers = request(page)
        if "script-src 'self'" not in response_headers.get('Content-Security-Policy', ''):
            raise AssertionError('Missing content security policy')
        assets.feed(body.decode('utf-8'))
    for path in sorted(assets.paths):
        body, _ = request(path)
        if not body:
            raise AssertionError('Empty static resource: ' + path)
    if password is not None:
        request('/auth/logout', headers=headers, body={})
        request('/api/bootstrap', status=401)
    return {'access': mode, 'static_resources': len(assets.paths), 'empty_install': expect_empty,
            'health': 'passed', 'request_protection': 'passed'}


def main():
    result = check_application(os.environ.get('SEEDHARBOR_TEST_URL', 'http://127.0.0.1:8765'),
        os.environ.get('SEEDHARBOR_TEST_PASSWORD', 'temporary-ci-password'))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
