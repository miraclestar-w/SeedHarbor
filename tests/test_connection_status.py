import threading
from types import SimpleNamespace
from qbclean.connection_status import ConnectionStatus
from qbclean.models import Connection


def factories(calls, failure=False):
    class QB:
        def __init__(self, _): self.client = SimpleNamespace()
        def login(self):
            calls.append('version')
            if failure: raise RuntimeError('secret-in-exception')
            return 'v4.6.4'
        def close(self): calls.append('close')
    class NAS:
        def __init__(self, _): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request, timeout):
            assert request == {'op': 'probe'} and timeout == 8
            calls.append('probe')
            return {'python': '3.11'}
    return QB, NAS


def test_status_is_lightweight_cached_and_never_persisted():
    status = ConnectionStatus(); calls = []
    qb, nas = factories(calls)
    config = Connection(qb_url='http://test', ssh_host='nas', ssh_username='test')
    first = status.check(config, qb, nas)
    assert first['qb']['status'] == first['nas']['status'] == 'online'
    assert first['qb']['last_success'] == first['qb']['checked_at']
    assert set(calls) == {'version', 'close', 'probe'}
    calls.clear()
    assert status.check(config, qb, nas) == first and calls == []
    assert status.check(config, qb, nas, force=True) == first and calls == []


def test_failure_keeps_success_timestamp_but_hides_exception_secrets():
    status = ConnectionStatus(); calls = []; config = Connection(qb_url='http://test')
    status.values['qb']['last_success'] = 100
    qb, nas = factories(calls, failure=True)
    result = status.check(config, qb, nas)
    assert result['qb']['status'] == 'offline' and result['qb']['last_success'] == 100
    assert 'secret' not in str(result)
    assert result['nas']['status'] == 'unconfigured' and 'probe' not in calls


def test_reset_while_checking_discards_old_connection_result():
    status=ConnectionStatus();started=threading.Event();resume=threading.Event();calls=[]
    qb,nas=factories(calls)
    class SlowQB(qb):
        def login(self):
            started.set();assert resume.wait(3);return super().login()
    thread=threading.Thread(target=lambda:status.check(Connection(qb_url='http://test'),SlowQB,nas));thread.start()
    assert started.wait(3)
    assert status.check(Connection(qb_url='http://test'),qb,nas)['checking']
    status.reset();resume.set();thread.join(3)
    assert not thread.is_alive()
    assert status.view()['qb']['status']=='unknown' and not status.view()['checking']


def test_outdated_config_is_not_probed_after_reset():
    status=ConnectionStatus();old=status.generation;status.reset();calls=[]
    qb,nas=factories(calls)
    result=status.check(Connection(qb_url='http://test'),qb,nas,expected_generation=old)
    assert calls==[] and result['qb']['status']=='unknown'


def test_failed_ssh_auth_closes_transport(monkeypatch):
    import pytest
    from qbclean.ssh import NASClient
    closed=[]
    class Client:
        def load_system_host_keys(self): pass
        def set_missing_host_key_policy(self, _): pass
        def connect(self, *a, **k): raise RuntimeError('auth failed')
        def close(self): closed.append(True)
    monkeypatch.setattr('qbclean.ssh.paramiko.SSHClient',Client)
    with pytest.raises(RuntimeError):
        with NASClient(Connection(qb_url='http://test', ssh_host='nas', ssh_username='test')): pass
    assert closed==[True]


def test_transmission_probe_reports_enabled_and_disabled_clients_independently():
    calls=[]
    qb,nas=factories(calls)
    class TR(qb):
        def login(self):
            calls.append('transmission-session')
            return 'Transmission 4.1.0'
    status=ConnectionStatus()
    result=status.check(Connection(qb_enabled=False,transmission_enabled=True,transmission_url='http://test/transmission/rpc'),qb,nas,transmission_factory=TR)
    assert result['qb']['status']=='disabled'
    assert result['transmission']['status']=='online'
    assert calls==['transmission-session','close']
