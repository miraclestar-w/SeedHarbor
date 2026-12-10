"""Isolate application state and Python networking before test collection."""
import ipaddress
import os
import socket
import sys
import tempfile
import types

import pytest
from hypothesis import settings

settings.register_profile('ci', max_examples=250, deadline=None, derandomize=True)
settings.register_profile('stress', max_examples=2000, deadline=None)
settings.load_profile(os.environ.get('HYPOTHESIS_PROFILE', 'ci'))


_isolation_active = False
_audit_installed = False
_proxy_variables = {'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'}


def _is_application_environment(name):
    return name.startswith(('QBCLEAN_', 'SEEDHARBOR_')) or name.lower() in _proxy_variables


def _loopback(host):
    if isinstance(host, bytes):
        host = host.decode('ascii', errors='replace')
    if host is None or str(host).lower().rstrip('.') == 'localhost':
        return True
    try:
        address = ipaddress.ip_address(host)
    except (ValueError, TypeError):
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback


def _network_audit(event, arguments):
    if not _isolation_active or not event.startswith('socket.'):
        return
    host = None
    if event in {'socket.connect', 'socket.sendto', 'socket.sendmsg'}:
        connection, address = arguments[:2]
        if connection.family not in (socket.AF_INET, socket.AF_INET6) or address is None:
            return
        host = address[0]
    elif event in {'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr'}:
        host = arguments[0]
    elif event == 'socket.getnameinfo':
        host = arguments[0][0]
    else:
        return
    if not _loopback(host):
        raise PermissionError(f'pytest isolation blocked non-loopback network access: {host!r}')


def pytest_configure(config):
    global _isolation_active, _audit_installed
    directory = tempfile.TemporaryDirectory(prefix='seedharbor-pytest-')
    inherited = {key: value for key, value in os.environ.items() if _is_application_environment(key)}
    for key in inherited:
        del os.environ[key]
    os.environ.update(QBCLEAN_DATA=directory.name, QBCLEAN_ACCESS='local', QBCLEAN_BIND='127.0.0.1')
    config._seedharbor_test_isolation = (directory, inherited)
    if not _audit_installed:
        sys.addaudithook(_network_audit)
        _audit_installed = True
    _isolation_active = True


def pytest_unconfigure(config):
    global _isolation_active
    _isolation_active = False
    state = getattr(config, '_seedharbor_test_isolation', None)
    if state is None:
        return
    directory, inherited = state
    for key in list(os.environ):
        if _is_application_environment(key):
            del os.environ[key]
    os.environ.update(inherited)
    directory.cleanup()


@pytest.fixture(autouse=True)
def isolated_application_data(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'application-data'))


@pytest.fixture
def native_worker(monkeypatch):
    if os.name != 'nt':
        from qbclean import remote
        return remote
    from qbclean.ssh import worker_source
    source = worker_source()
    paths = types.ModuleType('seedharbor_paths')
    exec(source['paths'], paths.__dict__)
    monkeypatch.setitem(sys.modules, 'seedharbor_paths', paths)
    worker = types.ModuleType('worker_test')
    exec(source['common'], worker.__dict__)
    exec(source['windows'], worker.__dict__)
    return worker
