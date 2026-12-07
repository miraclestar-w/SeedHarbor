"""Read-only checks for a bundled desktop binary, always with empty temporary data."""
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request


def check_backend(backend):
    from .updates import current_version
    from urllib.parse import urlsplit
    parsed = urlsplit(backend.url)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1':
        raise ValueError('Desktop checks require loopback')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def request(path, headers=None, status=200):
        try:
            response = opener.open(urllib.request.Request(backend.url + path, headers=headers or {}), timeout=10)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            if response.status != status:
                raise AssertionError('Unexpected response status: ' + path)
            return response.read()
    data = json.loads(request('/api/bootstrap'))
    if data['has_snapshot'] or any(data['connection'].get(key) for key in
            ('qb_url', 'transmission_url', 'ssh_host', 'ssh_username')):
        raise AssertionError('Desktop test must use empty data')
    if data['access']['mode'] != 'local':
        raise AssertionError('Desktop must remain local')
    request('/api/bootstrap', {'Origin': 'https://invalid.example'}, 403)
    request('/api/bootstrap', {'Host': 'invalid.example'}, 403)
    request('/api/history', status=403)
    headers = {'X-Local-Token': data['token']}
    if json.loads(request('/api/data', headers)) is not None or json.loads(request('/api/history', headers)) != []:
        raise AssertionError('Desktop contains unexpected user data')
    class Assets(HTMLParser):
        paths = set()
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            value = attrs.get('src') or attrs.get('href') or ''
            if tag in ('script', 'link', 'img', 'use') and value.startswith('/static/'):
                self.paths.add(value.split('#')[0])
    assets = Assets()
    for path in ('/', '/static/help.html'):
        assets.feed(request(path).decode('utf-8'))
    for path in assets.paths:
        if not request(path):
            raise AssertionError('Missing desktop resource: ' + path)
    for name in ('remote.py', 'remote_windows.py', 'paths.py'):
        if not (Path(__file__).parent / name).is_file():
            raise AssertionError('Missing remote executor')
    from .ssh import worker_source
    for name, source in worker_source().items():
        compile(source, '<packaged-' + name + '>', 'exec')
    state = backend.module.state
    state.job = {'status': 'running', 'kind': 'execute'}
    try:
        if backend.can_close() or state.shutting_down:
            raise AssertionError('Closing interrupted an active job')
    finally:
        state.job = None
    return {'status': 'passed', 'platform': sys.platform, 'python': sys.version.split()[0],
            'app_version': current_version(),
            'frozen': bool(getattr(sys, 'frozen', False)), 'empty_install': True,
            'static_resources': len(assets.paths), 'request_protection': 'passed',
            'busy_close_protection': 'passed'}


def check_window(window, backend, report):
    def progress(stage):
        Path(report).write_text(json.dumps({'status': 'running', 'stage': stage}), encoding='utf-8')
    progress('backend checks')
    result = check_backend(backend)
    def js(expression):
        # evaluate_js wraps the code in eval(), which our CSP intentionally forbids.
        return json.loads(window.run_js('JSON.stringify((() => {' + expression + '})())'))
    progress('waiting for native page load')
    if not window.events.loaded.wait(30):
        raise RuntimeError('Desktop page load timed out')
    progress('waiting for UI initialization')
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            if js("return typeof token!=='undefined' && Boolean(token) && typeof scopeInfo!=='undefined' && Boolean(scopeInfo)"):
                break
        except Exception:
            pass
        time.sleep(.1)
    else:
        raise RuntimeError('Desktop UI initialization timed out')
    notice = js("return document.querySelector('#notice').textContent")
    if '初始化失败' in notice:
        raise RuntimeError('Desktop UI initialization failed')
    for page in ('settings', 'sites', 'crossseed', 'disk', 'overview'):
        progress('navigation: ' + page)
        actual = js('showPage(' + json.dumps(page) + '); return document.body.dataset.page')
        if actual != page:
            raise AssertionError('Desktop navigation failed')
    progress('appearance and preferences')
    if js("chooseAppearance('theme','light');return document.documentElement.dataset.theme") != 'light':
        raise AssertionError('Desktop appearance failed')
    saved = js("return localStorage.getItem('seedharbor.appearance')")
    if json.loads(saved)['theme'] != 'light':
        raise AssertionError('Desktop preferences unavailable')
    # Exercise the actual closing handler registered on the native window.
    state = backend.module.state
    progress('busy close protection')
    with state.lock:
        state.job = {'status': 'running', 'kind': 'execute'}
    try:
        if not window.events.closing.set() or state.shutting_down:
            raise AssertionError('Native close handler did not preserve active work')
    finally:
        with state.lock:
            state.job = None
    window.events.loaded.clear()
    progress('page reload')
    window.load_url(backend.url)
    if not window.events.loaded.wait(20):
        raise RuntimeError('Desktop page reload timed out')
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if js("return document.documentElement.dataset.theme==='light' && typeof token!=='undefined' && Boolean(token)"):
            break
        time.sleep(.1)
    else:
        raise AssertionError('Desktop preferences did not survive page reload')
    window.run_js("chooseAppearance('theme','dark')")
    result.update(native_window='passed', navigation='passed', appearance='passed',
                  closing_handler='passed', preferences_reload='passed')
    Path(report).write_text(json.dumps(result, indent=2), encoding='utf-8')
    window.destroy()
