import copy
import os
import time
import pytest
from fastapi.testclient import TestClient
from test_review_regressions import execution
from test_server import context
from test_engine import A
from qbclean.models import Selection


@pytest.mark.skipif(os.name == 'nt', reason='POSIX worker integration; Windows worker has its own tests')
def test_execute_samples_space_and_automatically_verifies_only_successes(execution):
    server, root, snapshot, remote, calls, mode, capture = execution
    plan = server.plan(Selection(hashes=[A], delete_task_files=True))
    server.execute_plan(plan, lambda *a: None)
    report = server.state.report
    assert report['status'] == 'done'
    assert report['verification']['status'] == 'verified'
    assert report['verification']['absent'] == 2
    assert report['space']['before']['volumes'] and report['space']['after']['volumes']
    assert 'scan' not in calls and calls.count('delete') == 1


def wait_job(server):
    for _ in range(400):
        if server.state.job['status'] != 'running': return
        time.sleep(.005)
    pytest.fail('background job did not finish')


def test_reverify_is_readonly_and_does_not_replay_old_cleanup(context, monkeypatch):
    server, client, headers = context
    record = {'plan_id': 'old', 'scope': server.cleanup_scope(), 'checkpoint_at': 1, 'status': 'done',
              'removed_tasks': ['a'], 'deleted_files': ['/data/file'], 'removed_directories': [], 'operations': []}
    server.save('execution-old.json', record)
    server.state.snapshot = {'torrents': [{'hash': 'a'}], 'cleanup_checkpoint': 2}
    original = copy.deepcopy(server.state.snapshot)
    class Client:
        def infos(self): return [{'hash': 'a'}]
        def close(self): pass
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request, **kwargs):
            assert request == {'op': 'inspect_outcomes', 'paths': ['/data/file']}
            return {'results': [{'path': '/data/file', 'status': 'present'}]}
    monkeypatch.setattr(server, 'downloader_client', Client);monkeypatch.setattr(server, 'NASClient', NAS)
    response = client.post('/api/history/old/verify', headers=headers)
    assert response.status_code == 200 and response.json()['plan_id'] == 'old'
    wait_job(server)
    saved = server.read('execution-old.json', {})
    assert saved['verification']['status'] == 'changed'
    assert saved['verification']['present'] == 2
    assert saved['checkpoint_at'] == 1 and saved['removed_tasks'] == ['a']
    assert server.state.snapshot == original


@pytest.mark.parametrize('block', ['scope', 'pending', 'running'])
def test_verification_respects_scope_pending_operations_and_job_lock(context, block):
    server, client, headers = context
    record = {'plan_id': 'old', 'scope': server.cleanup_scope(), 'status': 'done', 'removed_tasks': ['a']}
    if block == 'scope': record['scope'] = 'other'
    if block == 'pending': record['operations'] = [{'kind': 'tasks', 'pending': ['a']}]
    if block == 'running': server.state.job = {'status': 'running', 'title': 'test'}
    server.save('execution-old.json', record)
    assert client.post('/api/history/old/verify', headers=headers).status_code in (400, 409)


def test_space_read_failure_does_not_change_completed_history(context, monkeypatch):
    server, _, _ = context
    report = {'status': 'done', 'deleted_files': ['/a'], 'space': {'before': {'volumes': [{'path': '/disk'}]}}}
    def offline(*a): raise TimeoutError()
    monkeypatch.setattr(server, 'NASClient', offline)
    server.refresh_report_space(report)
    assert report['status'] == 'done' and report['deleted_files'] == ['/a']
    assert report['space']['error']


def test_capacity_preserves_separate_volumes_and_caches_locally(context, monkeypatch):
    server, client, headers = context
    server.state.policy.scan_roots = ['/disk1/media', '/disk2/media']
    calls = []
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request, **kwargs):
            calls.append(request)
            assert request == {'op': 'capacity', 'paths': ['/disk1/media', '/disk2/media']}
            return {'volumes': [{'path': '/disk1', 'dev': 1}, {'path': '/disk2', 'dev': 2}], 'checked_at': 10}
    monkeypatch.setattr(server, 'NASClient', NAS)
    assert len(client.post('/api/storage', headers=headers).json()['volumes']) == 2
    assert len(client.get('/api/storage', headers=headers).json()['volumes']) == 2
    assert len(calls) == 1 and server.read('storage.json', {})['checked_at'] == 10
    server.state.connection.ssh_host = 'other'
    assert client.get('/api/storage', headers=headers).json()['volumes'] == []


def test_empty_cleanup_is_not_reported_as_verified(context):
    server, client, headers = context
    server.save('execution-empty.json', {'plan_id': 'empty', 'scope': server.cleanup_scope(), 'status': 'error'})
    response = client.post('/api/history/empty/verify', headers=headers)
    assert response.status_code == 400 and '没有已完成' in response.json()['detail']
    assert server.state.job is None


@pytest.mark.skipif(os.name == 'nt', reason='POSIX namespace substitution')
@pytest.mark.parametrize('conflict', [False, True])
def test_staged_substitution_preserves_files_and_refreshes_metadata(execution, monkeypatch, conflict):
    from qbclean import remote as worker, operations, history
    server, root, _, _, calls, _, _ = execution
    path = root / 'a.mkv'
    plan = server.plan(Selection(hashes=[A], delete_task_files=True))
    rename = os.rename

    def replace_at_detach(src, dst, **kwargs):
        path.unlink()
        path.write_bytes(b'unapproved replacement')
        rename(src, dst, **kwargs)
        if conflict:
            path.write_bytes(b'new occupant')

    monkeypatch.setattr(worker.os, 'rename', replace_at_detach)
    with pytest.raises(ValueError, match='停止后续删除'):
        server.execute_plan(plan, lambda *a: None)
    report = server.state.report
    assert report['deleted_files'] == [] and report['removed_tasks'] == [A]
    assert calls.count('delete') == 1
    if conflict:
        staging = root / worker.staging_name(path.name)
        assert report['recovery_paths'] == {str(path): str(staging)}
        assert operations.pending(report) and str(path) in report['pending_metadata']
        detail = history.detail(server.DATA, plan['id'], report)
        assert detail['estimated_reclaim'] == 0 and detail['recovery_paths'] == report['recovery_paths']
        with pytest.raises(ValueError, match='结果待核实'):
            server.require_reconciled()
        assert (staging / 'entry').read_bytes() == b'unapproved replacement'
        assert path.read_bytes() == b'new occupant'
        # User retains both objects before the read-only recheck.
        os.replace(staging / 'entry', root / 'recovered')
        staging.rmdir()
        server.reconcile_report(report)
        assert not operations.pending(report) and not report['pending_metadata']
        assert not report['recovery_paths'] and report['deleted_files'] == []
        assert (root / 'recovered').read_bytes() == b'unapproved replacement'
    else:
        assert path.read_bytes() == b'unapproved replacement'
        assert not operations.pending(report) and not report['pending_metadata']
    assert report['disk_updates'][str(path)]['ino'] == path.stat().st_ino
    assert report['disk_updates'][str(path)]['ctime_ns'] == path.stat().st_ctime_ns
    assert calls.count('delete') == 1


@pytest.mark.parametrize('reverse', [False, True])
def test_duplicate_metadata_observations_do_not_clear_pending_paths(context, monkeypatch, reverse):
    server, _, _ = context
    report = {'scope': server.cleanup_scope(), 'plan_id': 'ambiguous', 'pending_metadata': ['/data/a'], 'operations': []}
    rows = [{'path': '/data/a', 'status': 'missing'}, {'path': '/data/a', 'status': 'present', 'file': {'size': 10}}]
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request, **kwargs):
            assert request['op'] == 'inspect_outcomes'
            return {'results': rows[::-1] if reverse else rows}
    monkeypatch.setattr(server, 'NASClient', NAS)
    server.reconcile_report(report)
    assert report['pending_metadata'] == ['/data/a'] and report['disk_updates'] == {}


@pytest.mark.skipif(os.name == 'nt', reason='POSIX directory staging')
def test_directory_recovery_stops_parent_cleanup_and_keeps_journal(execution, monkeypatch):
    from qbclean import remote as worker, operations
    server, root, snapshot, _, calls, _, capture = execution
    parent = root / 'release'
    folder = parent / 'episode'
    folder.mkdir(parents=True)
    os.replace(root / 'a.mkv', folder / 'a.mkv')
    snapshot['files'][A][0]['name'] = 'release/episode/a.mkv'
    snapshot['torrents'][0]['content_path'] = str(folder / 'a.mkv')
    capture()
    plan = server.plan(Selection(hashes=[A], delete_task_files=True))
    assert {d['path'] for d in plan['directories']} == {str(parent), str(folder)}
    rename = os.rename

    def replace_directory(src, dst, **kwargs):
        if src == folder.name:
            folder.rmdir()
            folder.mkdir()
            (folder / 'keep').write_bytes(b'concurrent contents')
        rename(src, dst, **kwargs)
        if src == folder.name:
            folder.mkdir()  # Block restoration without overwriting this directory.

    monkeypatch.setattr(worker.os, 'rename', replace_directory)
    with pytest.raises(ValueError, match='空目录暂存操作未完成'):
        server.execute_plan(plan, lambda *a: None)
    report = server.state.report
    assert report['removed_directories'] == [] and len(report['deleted_files']) == 1
    staging = parent / worker.staging_name(folder.name)
    assert (staging / 'entry' / 'keep').read_bytes() == b'concurrent contents'
    assert parent.is_dir() and folder.is_dir()
    op, = operations.pending(report)
    assert op['kind'] == 'directories' and op['pending'] == [str(folder)]
    assert calls.count('rmdir') == 1 and report['recovery_paths'] == {str(folder): str(staging)}
