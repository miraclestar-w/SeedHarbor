import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from qbclean import desktop, runtime


def test_desktop_never_inherits_public_server_settings(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_BIND', '0.0.0.0')
    monkeypatch.setenv('QBCLEAN_ACCESS', 'password')
    monkeypatch.setenv('QBCLEAN_PASSWORD_FILE', '/private/password')
    monkeypatch.setenv('QBCLEAN_TRUSTED_PROXIES', '0.0.0.0/0')
    monkeypatch.setenv('QBCLEAN_SECURE_COOKIE', '1')
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'wrong'))
    desktop.configure_environment(tmp_path)
    assert runtime.settings()['host'] == '127.0.0.1'
    assert not runtime.settings()['proxy_headers']
    assert runtime.data_directory() == tmp_path
    assert os.environ['QBCLEAN_ACCESS'] == 'local'
    assert not os.environ.get('QBCLEAN_PASSWORD_FILE')
    assert not os.environ.get('QBCLEAN_SECURE_COOKIE')


def test_desktop_data_directory_uses_user_location(monkeypatch, tmp_path):
    monkeypatch.delenv('QBCLEAN_DATA', raising=False)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'AppData/Local'))
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / '.local/share'))
    assert runtime.data_directory(installed=True).is_relative_to(tmp_path)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert runtime.data_directory().is_relative_to(tmp_path)


def test_second_process_cannot_use_same_data_directory_and_exit_releases_lock(tmp_path):
    code = 'from qbclean.runtime import DataLock; import sys\nwith DataLock(sys.argv[1]): pass'
    with runtime.DataLock(tmp_path):
        attempt = subprocess.run([sys.executable, '-c', code, str(tmp_path)], capture_output=True, timeout=10)
        assert attempt.returncode != 0
    subprocess.run([sys.executable, '-c', code, str(tmp_path)], check=True, timeout=10)


def test_desktop_listener_is_loopback_stable_and_does_not_fall_back_to_another_origin(tmp_path):
    first = desktop.bind_listener(tmp_path)
    try:
        host, port = first.getsockname()
        assert host == '127.0.0.1'
        assert json.loads((tmp_path / 'desktop-port.json').read_text()) == port
        with pytest.raises(RuntimeError, match='端口'):
            desktop.bind_listener(tmp_path)
    finally:
        first.close()
    second = desktop.bind_listener(tmp_path)
    assert second.getsockname()[1] == port
    second.close()


@pytest.mark.parametrize('value', ['"8765"', 'null', '{}', 'true', '-1'])
def test_invalid_desktop_port_record_is_not_used(tmp_path, value):
    (tmp_path / 'desktop-port.json').write_text(value)
    listener = desktop.bind_listener(tmp_path)
    assert listener.getsockname()[1] >= 1024
    listener.close()


def test_close_guard_preserves_running_work_and_reserves_idle_shutdown():
    state = SimpleNamespace(lock=threading.RLock(), job={'status': 'running'}, shutting_down=False)
    assert not desktop.reserve_shutdown(state)
    assert not state.shutting_down
    state.job['status'] = 'done'
    assert desktop.reserve_shutdown(state)
    assert state.shutting_down


def test_backend_starts_on_isolated_data_and_releases_port(tmp_path):
    report = tmp_path / 'report.json'
    env = dict(os.environ, QBCLEAN_DATA=str(tmp_path / 'do-not-touch'), QBCLEAN_BIND='0.0.0.0')
    subprocess.run([sys.executable, '-m', 'qbclean.desktop', '--backend-test', str(report)],
                   env=env, check=True, timeout=45)
    result = json.loads(report.read_text())
    assert result['status'] == 'passed'
    assert result['static_resources'] >= 20
    assert result['busy_close_protection'] == 'passed'
    assert not (tmp_path / 'do-not-touch').exists()


def test_shutdown_drains_inflight_response_and_lifespan_before_releasing_lock(tmp_path):
    script = r'''
import asyncio, json, sys, threading
from contextlib import asynccontextmanager
from pathlib import Path
import httpx
from fastapi import FastAPI
from qbclean import desktop
from qbclean.runtime import DataLock
directory = Path(sys.argv[1])
desktop.configure_environment(directory)
from qbclean import server
entered, completed = threading.Event(), threading.Event()
@asynccontextmanager
async def lifespan(app):
    yield
    assert completed.is_set(), 'response must finish before lifespan closes'
    assert lock.file is not None
    (directory / 'lifespan-complete').touch()
app = FastAPI(lifespan=lifespan)
@app.get('/drain')
async def drain():
    entered.set()
    await asyncio.sleep(1.6)
    completed.set()
    return {'drained': True}
server.app = app
with DataLock(directory) as lock:
    backend = desktop.DesktopServer(directory)
    backend.start()
    responses = []
    def request():
        responses.append(httpx.get(backend.url + '/drain', timeout=10, trust_env=False))
    client = threading.Thread(target=request, daemon=True)
    client.start()
    assert entered.wait(5)
    assert backend.can_close()
    assert server.state.shutting_down
    backend.begin_stop()
    backend.stop()
    client.join(5)
    assert not backend.thread.is_alive()
    assert responses and responses[0].status_code == 200
    assert (directory / 'lifespan-complete').is_file()
assert lock.file is None
with DataLock(directory): pass
print(json.dumps({'drained': True, 'lifespan': True}))
'''
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path / 'data')],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['drained']


def test_stop_before_start_is_idempotent_and_releases_listener(tmp_path):
    backend = desktop.DesktopServer(tmp_path)
    backend.begin_stop()
    backend.stop()
    backend.stop()
    assert backend.stopping.is_set()
    assert backend.listener.fileno() == -1
