"""Exercise the guard through real socket APIs, without a remote destination."""
import os
from pathlib import Path
import socket
import subprocess
import sys

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


_collection_data = Path(os.environ['QBCLEAN_DATA'])


def test_application_state_is_isolated_before_collection_and_per_test(tmp_path):
    from qbclean.runtime import data_directory

    assert _collection_data.is_dir()
    assert _collection_data.name.startswith('seedharbor-pytest-')
    assert _collection_data != Path(__file__).resolve().parents[1] / '.local'
    assert data_directory() == (tmp_path / 'application-data').resolve()


@pytest.mark.parametrize('address', [('192.0.2.1', 22), ('198.51.100.2', 8080), ('2001:db8::1', 443)])
def test_real_connections_are_blocked_before_connect(address):
    family = socket.AF_INET6 if ':' in address[0] else socket.AF_INET
    with socket.socket(family) as connection:
        connection.settimeout(0.01)
        with pytest.raises(PermissionError, match='pytest isolation blocked'):
            connection.connect(address)


@pytest.mark.parametrize('resolve', [
    lambda: socket.getaddrinfo('nas.invalid', 22),
    lambda: socket.gethostbyname('downloader.invalid'),
    lambda: socket.gethostbyaddr('192.0.2.1'),
    lambda: socket.getnameinfo(('192.0.2.1', 80), 0),
])
def test_remote_dns_is_blocked_before_resolution(resolve):
    with pytest.raises(PermissionError, match='pytest isolation blocked'):
        resolve()


def test_udp_cannot_bypass_connection_guard():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
        with pytest.raises(PermissionError, match='pytest isolation blocked'):
            connection.sendto(b'probe', ('192.0.2.1', 53))


def test_environment_flag_does_not_disable_guard(monkeypatch):
    monkeypatch.setenv('QBCLEAN_TEST_ALLOW_NETWORK', '1')
    with pytest.raises(PermissionError, match='pytest isolation blocked'):
        socket.getaddrinfo('nas.invalid', 22)


def test_temporary_loopback_server_is_allowed():
    assert socket.getaddrinfo('localhost', 80)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        listener.settimeout(2)
        with socket.create_connection(listener.getsockname(), timeout=2) as client:
            server, _ = listener.accept()
            with server:
                server.settimeout(2)
                client.sendall(b'local test')
                assert server.recv(64) == b'local test'


def test_mock_transports_and_testclient_remain_available():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
        assert client.get('https://downloader.invalid/api').status_code == 200
    app = FastAPI()

    @app.get('/')
    def index():
        return {'isolated': True}

    with TestClient(app) as client:
        assert client.get('/').json() == {'isolated': True}


def test_pytest_startup_replaces_inherited_private_state_and_proxies(tmp_path):
    private = tmp_path / 'private-state'
    private.mkdir()
    marker = private / 'config.json'
    marker.write_text('{"private": true}', encoding='utf-8')
    suite = tmp_path / 'suite'
    suite.mkdir()
    (suite / 'conftest.py').write_text(Path(__file__).with_name('conftest.py').read_text(encoding='utf-8'), encoding='utf-8')
    (suite / 'test_probe.py').write_text('''
import os
from pathlib import Path

assert Path(os.environ['QBCLEAN_DATA']).name.startswith('seedharbor-pytest-')
assert 'QBCLEAN_PASSWORD' not in os.environ
assert 'SEEDHARBOR_TEST_SECRET' not in os.environ
assert 'HTTP_PROXY' not in os.environ
assert 'https_proxy' not in os.environ

def test_environment(tmp_path):
    assert Path(os.environ['QBCLEAN_DATA']) == tmp_path / 'application-data'
    assert os.environ['QBCLEAN_ACCESS'] == 'local'
    assert os.environ['QBCLEAN_BIND'] == '127.0.0.1'
''', encoding='utf-8')
    env = dict(os.environ, QBCLEAN_DATA=str(private), QBCLEAN_PASSWORD='private-test-value',
               SEEDHARBOR_TEST_SECRET='private-test-value', HTTP_PROXY='http://127.0.0.1:9',
               https_proxy='http://127.0.0.1:9', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', str(suite)], cwd=suite,
                            env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert list(private.iterdir()) == [marker]
    assert marker.read_text(encoding='utf-8') == '{"private": true}'
