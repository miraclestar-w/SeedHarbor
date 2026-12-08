import importlib
import re
import time

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from qbclean.access import Access
from qbclean.runtime import settings


@pytest.fixture
def protected(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path))
    monkeypatch.setenv('QBCLEAN_ACCESS', 'password')
    monkeypatch.setenv('QBCLEAN_ALLOWED_HOSTS', 'testserver,localhost')
    monkeypatch.setenv('QBCLEAN_PASSWORD', 'test-only-long-password')
    from qbclean import server
    importlib.reload(server)
    with TestClient(server.app) as client:
        yield server, client


def sign_in(client):
    return client.post('/auth/login', json={'password': 'test-only-long-password'})


def api_operations(routes, prefix=''):
    for route in routes:
        included = getattr(route, 'original_router', None)
        if included is not None:
            yield from api_operations(included.routes, prefix + route.include_context.prefix)
        elif hasattr(route, 'routes'):
            yield from api_operations(route.routes, prefix + route.path)
        else:
            path = prefix + getattr(route, 'path', '')
            if path.startswith('/api/'):
                for method in sorted(getattr(route, 'methods', ())):
                    yield method, path


def test_api_inventory_includes_nested_hidden_routes_and_all_methods():
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    parent = APIRouter(prefix='/api')
    child = APIRouter()

    @child.api_route('/hidden/{ident}', methods=['GET', 'POST', 'DELETE'], include_in_schema=False)
    def hidden(ident: str):
        return ident

    parent.include_router(child, prefix='/nested')
    app.include_router(parent, prefix='/v1')
    # Mount prefixes count too; this is deliberately absent from OpenAPI.
    root = FastAPI()
    root.mount('/api/test', app)
    assert set(api_operations(root.routes)) == {
        (method, '/api/test/v1/api/nested/hidden/{ident}') for method in ('GET', 'POST', 'DELETE')
    }


def test_every_registered_api_operation_rejects_before_business_dispatch(protected, monkeypatch):
    server, client = protected
    operations = set(api_operations(server.app.routes))
    schema = {
        (method.upper(), path)
        for path, methods in server.app.openapi()['paths'].items() if path.startswith('/api/')
        for method in methods if method.upper() in {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE'}
    }
    assert schema and schema <= operations
    assert ('GET', '/api/bootstrap') in operations
    original_dispatch = server.app.router.middleware_stack
    allow_bootstrap = False

    async def dispatch_tripwire(scope, receive, send):
        if scope['type'] == 'http' and scope['path'].startswith('/api/'):
            assert allow_bootstrap and scope['path'] == '/api/bootstrap', (
                'Unauthorized request reached API dispatch: ' + scope['method'] + ' ' + scope['path'])
        await original_dispatch(scope, receive, send)

    monkeypatch.setattr(server.app.router, 'middleware_stack', dispatch_tripwire)
    for method, template in sorted(operations):
        path = re.sub(r'\{[^}]+\}', 'isolation-probe', template)
        response = client.request(method, path)
        assert response.status_code == 401, (method, template, response.status_code)
        assert response.headers['cache-control'] == 'no-store'

    assert sign_in(client).status_code == 200
    allow_bootstrap = True
    for method, template in sorted(operations):
        path = re.sub(r'\{[^}]+\}', 'isolation-probe', template)
        response = client.request(method, path)
        expected = 200 if (method, template) == ('GET', '/api/bootstrap') else 403
        assert response.status_code == expected, (method, template, response.status_code)


def test_no_private_bootstrap_or_static_page_before_login(protected):
    server, client = protected
    server.state.connection.ssh_host = 'private-host'
    for path in ('/api/bootstrap', '/api/data', '/api/history', '/api/history/stats', '/api/history/private-record', '/api/report', '/api/storage', '/api/diagnostics', '/api/updates'):
        response = client.get(path)
        assert response.status_code == 401 and 'private-host' not in response.text
        assert response.headers['cache-control'] == 'no-store'
    assert client.get('/', follow_redirects=False).headers['location'] == '/login'
    assert client.get('/static/index.html', follow_redirects=False).status_code == 303
    assert client.get('/login').status_code == 200
    assert client.get('/healthz').json() == {'status': 'ok'}


def test_session_token_logout_and_cross_site_are_enforced(protected):
    server, client = protected
    assert client.post('/auth/login', json={'password': 'wrong'}).status_code == 401
    response = sign_in(client)
    assert response.status_code == 200
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'SameSite=strict' in cookie
    token = client.get('/api/bootstrap').json()['token']
    assert client.get('/api/history').status_code == 403
    headers = {'X-Local-Token': token}
    assert client.get('/api/history', headers=headers).status_code == 200
    for origin in ('https://evil.example', 'http://evil.example', 'https://testserver', 'null'):
        assert client.post('/auth/login', headers={'Origin': origin}, json={'password': 'test-only-long-password'}).status_code == 403
    assert client.get('/api/bootstrap', headers={'Host': 'evil.example'}).status_code == 403
    assert client.get('/api/bootstrap', headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    assert client.post('/auth/logout').status_code == 403
    assert client.post('/auth/logout', headers=headers).status_code == 200
    assert client.get('/api/bootstrap', headers=headers).status_code == 401


def test_expired_and_forged_sessions_rejected(protected):
    server, client = protected
    sign_in(client)
    server.access.sessions = {key: time.monotonic()-1 for key in server.access.sessions}
    assert client.get('/api/bootstrap').status_code == 401
    client.cookies.set(server.access.cookie, 'invented')
    assert client.get('/api/bootstrap').status_code == 401


def test_bad_login_body_does_not_echo_secret_and_limiter_is_bounded(protected):
    server, client = protected
    for payload in ([], {'password': {'private-secret': 'no'}}, {'password': 'x'*5000}):
        response = client.post('/auth/login', json=payload)
        assert response.status_code in (400, 413) and 'private-secret' not in response.text
    for _ in range(10):
        assert client.post('/auth/login', json={'password': 'wrong'}).status_code == 401
    assert sign_in(client).status_code == 429
    assert len(server.access.attempts) == 10


@pytest.mark.parametrize('env', [
    {'QBCLEAN_ACCESS': 'bad'}, {'QBCLEAN_ACCESS': 'password'},
    {'QBCLEAN_ACCESS': 'password', 'QBCLEAN_PASSWORD': 'short'},
    {'QBCLEAN_ACCESS': 'password', 'QBCLEAN_PASSWORD': 'long-enough-for-tests', 'QBCLEAN_ALLOWED_HOSTS': '*'},
])
def test_invalid_access_configuration_fails_closed(env):
    with pytest.raises(ValueError): Access(env)


def test_secret_file_and_secure_cookie(tmp_path):
    secret = tmp_path/'password';secret.write_text('test-password-from-file\n', encoding='utf-8')
    access = Access({'QBCLEAN_ACCESS': 'password', 'QBCLEAN_PASSWORD_FILE': str(secret), 'QBCLEAN_SECURE_COOKIE': '1'})
    app = FastAPI();access.install(app, tmp_path, lambda: 'token')
    with TestClient(app, base_url='https://localhost') as client:
        response = client.post('/auth/login', json={'password': 'test-password-from-file'})
        assert response.status_code == 200 and 'Secure' in response.headers['set-cookie']
    with TestClient(app, base_url='http://localhost') as client:
        assert client.post('/auth/login', json={'password': 'test-password-from-file'}).status_code == 403


def test_local_mode_cannot_be_opened_to_lan_by_binding_only(tmp_path):
    with pytest.raises(ValueError): settings({'QBCLEAN_BIND': '0.0.0.0'})
    assert settings({})['host'] == '127.0.0.1'
    assert settings({'QBCLEAN_BIND': '0.0.0.0', 'QBCLEAN_ACCESS': 'password'})['workers'] == 1
    assert not settings({})['proxy_headers']
    app = FastAPI();Access({}).install(app, tmp_path, lambda: 'token')
    with TestClient(app, base_url='http://localhost', client=('192.168.1.2', 1234)) as client:
        assert client.get('/api/bootstrap').status_code == 403


def test_utf8_durable_history_write(protected):
    server, _ = protected
    server.save('unicode.json', {'路径': 'D:\\下载\\电影', '名称': '泊种'}, durable=True)
    assert server.read('unicode.json', None)['名称'] == '泊种'
    assert (server.DATA/'unicode.json').read_bytes().decode('utf-8')
