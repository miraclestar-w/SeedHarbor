import copy
import json
import os
from types import SimpleNamespace

import httpx
import paramiko
import pytest

from qbclean.diagnostics import classify_error, support_export, collect
from qbclean.connection_status import ConnectionStatus
from qbclean.models import Connection, Policy
from qbclean.ssh import HostKeyUnconfirmed, PythonUnavailable
from test_server import context


@pytest.mark.parametrize('error,code',[(paramiko.AuthenticationException('secret'),'authentication'),
    (HostKeyUnconfirmed('private-host'),'host_key'),(PythonUnavailable('private-path'),'python'),
    (httpx.ConnectTimeout('private-url'),'timeout'),(httpx.ConnectError('private-url'),'network'),
    (json.JSONDecodeError('private', 'secret', 0),'endpoint'),(ValueError('invalid version'),'endpoint'),
    (RuntimeError('qBittorrent 需要登录'),'authentication'),
    (PermissionError('private-path'),'permission'),(RuntimeError('secret'),'unknown')])
def test_failure_codes_do_not_return_exception_content(error, code):
    result = classify_error(error)
    assert result['code'] == code
    assert 'secret' not in str(result) and 'private' not in str(result)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX directory worker')
def test_directory_diagnosis_never_walks_or_writes_and_rejects_aliases(tmp_path, monkeypatch):
    from qbclean import remote
    actual = tmp_path.resolve()
    (actual/'dir').mkdir()
    (actual/'file').write_text('kept')
    (actual/'link').symlink_to(actual/'dir')
    monkeypatch.setattr(os, 'walk', lambda *_: (_ for _ in ()).throw(AssertionError('no scan')))
    result = remote.dispatch({'op':'diagnose','paths':[str(actual/name) for name in ('dir','file','link','missing')]})
    assert [r['status'] for r in result['results']] == ['ok','not_directory','link','missing']
    assert (actual/'file').read_text() == 'kept'


def test_support_export_is_allowlisted_and_has_no_addresses_paths_or_task_names():
    report = {'checks':[{'service':'nas','status':'offline','code':'timeout','detail':'secret-host'}],
              'directories':[{'path':'/private-path','code':'permission','writable_hint':False}]}
    output = support_export(report, {'torrents':[{'name':'private-title'}]}, Policy())
    assert all(secret not in str(output) for secret in ('secret-host','private-path','private-title'))
    assert output['counts']['tasks'] == 1


@pytest.mark.skipif(os.name == 'nt', reason='POSIX directory worker')
def test_directory_io_error_is_not_misreported_as_symlink(monkeypatch):
    import errno
    from qbclean import remote
    def fail(_):
        raise OSError(errno.EIO, 'private disk')
    monkeypatch.setattr(remote, 'open_parent', fail)
    assert remote.diagnose_directories(['/data'])['results'] == [{'path':'/data','status':'error'}]


def test_diagnostic_job_is_readonly_and_returns_directory_actions(context, monkeypatch):
    from test_connection_status import factories
    from test_cleanup_acceptance import wait_job
    server, client, headers = context
    calls=[]
    qb,nas=factories(calls)
    class NAS(nas):
        def run(self, request, timeout):
            if request['op']=='diagnose':
                calls.append('diagnose')
                return {'results':[{'path':request['paths'][0],'status':'missing'}]}
            return super().run(request,timeout)
    monkeypatch.setattr(server,'QBClient',qb)
    monkeypatch.setattr(server,'NASClient',NAS)
    server.state.connection = Connection(qb_url='http://test',ssh_host='private',ssh_username='user')
    server.state.policy = Policy(scan_roots=['/private/downloads'])
    before=copy.deepcopy(server.state.policy.model_dump())
    assert client.post('/api/diagnostics',headers=headers,json={}).status_code==200
    assert wait_job(client,headers)['status']=='done'
    result=client.get('/api/diagnostics',headers=headers).json()
    assert result['directories'][0]['code']=='missing'
    assert server.state.policy.model_dump()==before and server.state.snapshot is None
    exported=client.get('/api/diagnostics/export',headers=headers).text
    assert 'private' not in exported
    assert set(calls)=={'version','close','probe','diagnose'}
