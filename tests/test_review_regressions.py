"""Full execution against temporary files and fake clients; no NAS/network access."""
import copy
import importlib
import json
import os

import pytest

from qbclean.engine import analyze, file_refs
from qbclean.models import Policy, Selection
from qbclean.remote import dispatch, scan
from qbclean.torrent_reader import TorrentReader
from test_engine import A, B, fixture_snapshot


@pytest.fixture
def execution(tmp_path, monkeypatch):
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'local'))
    from qbclean import server
    importlib.reload(server)
    root = (tmp_path / 'nas').resolve()
    root.mkdir()
    for name in ('a.mkv', 'b.mkv'):
        (root / name).write_bytes(name.encode())
    snapshot = fixture_snapshot(False)
    for task in snapshot['torrents']:
        task.update(save_path=str(root), content_path=str(root / (task['hash'][0] + '.mkv')))
    remote = copy.deepcopy(snapshot)
    calls, mode = [], {'operation': None, 'offline': False, 'partial': False}

    class QB(TorrentReader):
        def __init__(self, *_): pass
        def overview(self): return copy.deepcopy(remote)
        def infos(self):
            if mode['offline'] and mode.get('failed'): raise TimeoutError('offline')
            return copy.deepcopy(remote['torrents'])
        def files(self, h): return copy.deepcopy(remote['files'][h])
        def trackers(self, h): return []
        def delete_tasks(self, hashes):
            calls.append('tasks')
            journal = json.loads((server.DATA / 'last_report.json').read_text())
            assert journal['operations'][-1]['pending'] == hashes
            remote['torrents'] = [t for t in remote['torrents'] if t['hash'] not in hashes]
            remote['trackers'] = [{**t, 'hashes': [h for h in t['hashes'] if h not in hashes]} for t in remote['trackers']]
            if mode.get('after_tasks'): mode['after_tasks']()
            if mode['operation'] == 'tasks':
                mode['failed'] = True
                raise TimeoutError('lost response')
        def close(self): pass

    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request, **kwargs):
            op = request['op']
            calls.append(op)
            if mode['offline'] and mode.get('failed'): raise TimeoutError('offline')
            if op in ('delete', 'rmdir'):
                journal = server.read('execution-' + server.state.report['plan_id'] + '.json', {})
                assert journal['operations'][-1]['pending']
            if mode['partial'] and op == 'delete':
                dispatch({**request, 'files': request['files'][:1]})
                mode['failed'] = True
                raise TimeoutError('lost response after first unlink')
            result = dispatch(request)
            if op == mode['operation']:
                mode['failed'] = True
                raise TimeoutError('lost response')
            return result

    monkeypatch.setattr(server, 'QBClient', QB)
    monkeypatch.setattr(server, 'NASClient', NAS)
    server.state.policy = Policy(include_cross_seed=True)

    def capture():
        snapshot['disk'] = scan([str(root)], [])
        server.state.snapshot = copy.deepcopy(snapshot)
        server.state.disk_cache = snapshot['disk']
        server.state.structure_cache = server.state.view_cache = None
        remote.update(copy.deepcopy(snapshot))
    capture()
    return server, root, snapshot, remote, calls, mode, capture


@pytest.mark.parametrize('directory', [False, True])
@pytest.mark.parametrize('when', ['before_preview', 'before_execute', 'after_tasks'])
def test_new_symlink_is_checked_without_old_scan_hint(execution, directory, when):
    server, root, snapshot, remote, calls, mode, capture = execution
    if directory:
        (root / 'a').mkdir(); (root / 'b').mkdir()
        (root / 'a.mkv').rename(root / 'a' / 'video.mkv')
        (root / 'b.mkv').rename(root / 'b' / 'video.mkv')
        for task in snapshot['torrents']:
            relative = task['hash'][0] + '/video.mkv'
            task['content_path'] = str(root / relative)
            snapshot['files'][task['hash']] = [{'name': relative, 'size': 5}]
    capture()
    target = root / ('a/video.mkv' if directory else 'a.mkv')
    def change():
        kept = root / ('b/video.mkv' if directory else 'b.mkv')
        kept.unlink()
        if directory:
            (root / 'b').rmdir(); (root / 'b').symlink_to(root / 'a', target_is_directory=True)
        else:
            kept.symlink_to(target)
    if when == 'before_preview': change()
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    if when == 'before_preview':
        assert p['files'] == [] and p['protected_files']
        assert 'tasks' not in calls
        return
    if when == 'before_execute': change()
    else: mode['after_tasks'] = change
    with pytest.raises(ValueError, match='变化|仍被保留任务引用'):
        server.execute_and_sync(p, lambda *a: None)
    assert target.exists() and B in [t['hash'] for t in remote['torrents']]
    assert not server.state.report['deleted_files']
    assert ('tasks' in calls) == (when == 'after_tasks')
    assert 'scan' not in calls


@pytest.mark.parametrize('lost', [False, True])
def test_consecutive_hardlink_cleanups_refresh_remaining_metadata(execution, lost):
    server, root, snapshot, remote, calls, mode, capture = execution
    (root / 'b.mkv').unlink(); os.link(root / 'a.mkv', root / 'b.mkv')
    capture()
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    assert p['stats']['estimated_reclaim'] == 0
    if lost:
        mode['operation'] = 'delete'
        with pytest.raises(TimeoutError): server.execute_and_sync(p, lambda *a: None)
        mode['operation'] = None
    else:
        server.execute_and_sync(p, lambda *a: None)
    p2 = server.plan(Selection(hashes=[B], delete_task_files=True))
    assert p2['files'][0]['nlink'] == 1
    assert p2['files'][0]['ctime_ns'] == (root / 'b.mkv').stat().st_ctime_ns
    assert p2['stats']['estimated_reclaim'] == (root / 'b.mkv').stat().st_blocks * 512
    server.execute_and_sync(p2, lambda *a: None)
    assert not (root / 'b.mkv').exists()
    assert calls.count('delete') == 2 and 'scan' not in calls
    assert history_api(server, 'get', '/api/history/stats').json()['estimated_reclaim'] > 0


@pytest.mark.parametrize('operation', ['tasks', 'delete', 'rmdir'])
def test_lost_write_response_is_reconciled_without_repeating_mutation(execution, operation):
    server, root, snapshot, remote, calls, mode, capture = execution
    if operation == 'rmdir':
        (root / 'release').mkdir(); (root / 'a.mkv').rename(root / 'release' / 'a.mkv')
        snapshot['files'][A][0]['name'] = 'release/a.mkv'
        snapshot['torrents'][0]['content_path'] = str(root / 'release' / 'a.mkv')
        capture()
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    mode['operation'] = operation
    with pytest.raises(TimeoutError): server.execute_and_sync(p, lambda *a: None)
    r = server.state.report
    assert r['removed_tasks'] == [A]
    assert r['reconciliation']['status'] == 'done'
    assert not server.unresolved_reports()
    assert calls.count(operation) == 1
    assert r['auto_sync']['status'] == 'done'
    assert not r['deleted_files'] if operation == 'tasks' else len(r['deleted_files']) == 1
    if operation == 'rmdir': assert r['removed_directories'] == [str(root / 'release')]
    if operation == 'delete': assert str(root / 'a.mkv') not in {f['path'] for f in server.state.snapshot['disk']['files']}


def test_offline_reconciliation_survives_restart_and_blocks_new_cleanup(execution, monkeypatch):
    server, root, snapshot, remote, calls, mode, capture = execution
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    mode.update(operation='delete', offline=True)
    with pytest.raises(TimeoutError): server.execute_and_sync(p, lambda *a: None)
    assert not (root / 'a.mkv').exists()
    assert history_api(server, 'get', '/api/history/'+p['id']).json()['summary']['status'] == 'unknown'
    assert server.state.snapshot['needs_refresh']
    with pytest.raises(ValueError, match='待核实'): server.plan(Selection(hashes=[B]))
    response = history_api(server, 'delete', '/api/history/'+p['id'])
    assert response.status_code == 400 and '待核实' in response.json()['detail']
    server.state = server.State()
    assert server.unresolved_reports()
    mode['offline'] = False
    monkeypatch.setattr(server, 'start_job', lambda title, work, **kwargs: (work(lambda *a: None), {})[1])
    server.retry_reconciliation(p['id'])
    assert not server.unresolved_reports() and not server.state.snapshot['needs_refresh']
    assert server.state.report['deleted_files'] == [str(root / 'a.mkv')]
    assert calls.count('delete') == 1
    assert server.plan(Selection(hashes=[B]))['hashes'] == [B]


def test_partial_file_batch_preserves_known_and_unknown_outcomes(execution):
    server, root, snapshot, remote, calls, mode, capture = execution
    (root / 'extra.mkv').write_bytes(b'extra')
    snapshot['files'][A].append({'name': 'extra.mkv', 'size': 5})
    capture()
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    mode['partial'] = True
    with pytest.raises(TimeoutError): server.execute_and_sync(p, lambda *a: None)
    assert server.state.report['deleted_files'] == [str(root / 'a.mkv')]
    assert (root / 'extra.mkv').exists() and calls.count('delete') == 1


@pytest.mark.parametrize('actual_temp', [False, True])
def test_transmission_temporary_root_is_not_hypothetical_reuse(tmp_path, actual_temp):
    snapshot = fixture_snapshot(False)
    for h, directory in [(A, 'first'), (B, 'second')]:
        root = tmp_path / directory; root.mkdir()
        (root / 'movie.mkv').write_bytes(directory.encode())
        task = next(t for t in snapshot['torrents'] if t['hash'] == h)
        task.update(client_id='transmission', save_path=str(root), content_path=str(root / 'movie.mkv'), download_path=str(tmp_path / 'temp'))
        snapshot['files'][h] = [{'name': 'movie.mkv', 'size': 5}]
    (tmp_path / 'temp').mkdir()
    if actual_temp: (tmp_path / 'temp' / 'movie.mkv.part').write_bytes(b'data')
    snapshot['disk'] = scan([str(tmp_path)], [])
    view = analyze(snapshot, Policy())
    groups = view['cross_seed']['resources']
    assert len(groups) == (1 if actual_temp else 2)
    if not actual_temp:
        assert all(g['task_count'] == 1 and g['shared_files'] == 0 for g in groups)
        assert all(t['shared'] is False for t in view['tasks'])
        assert len([g for g in groups if 'a.pt' not in g['sites']]) == 1
    refs, _ = file_refs(snapshot, Policy())
    assert refs[str(tmp_path / 'temp' / 'movie.mkv.part')] == {A, B}


@pytest.mark.parametrize('changed_connection', [False, True])
def test_restart_replays_confirmed_journal_only_in_original_scope(execution, changed_connection):
    server, root, snapshot, remote, calls, mode, capture = execution
    server.store_snapshot(snapshot)
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    server.execute_and_sync(p, lambda *a: None)
    report = copy.deepcopy(server.state.report)
    # Simulate a crash after writing the execution journal, before cache/last_report.
    server.save('snapshot.json', snapshot)
    server.save('last_report.json', {'plan_id': 'older', 'status': 'done', 'checkpoint_at': 0})
    if changed_connection:
        server.save('connection.json', {'qb_url': 'http://another-nas.test'})
    restarted = server.State()
    assert restarted.report['plan_id'] == report['plan_id']
    assert (A in {t['hash'] for t in restarted.snapshot['torrents']}) == changed_connection
    assert (str(root / 'a.mkv') in {f['path'] for f in restarted.snapshot['disk']['files']}) == changed_connection


def test_complete_synced_journal_does_not_force_sync_again_after_restart(execution):
    server, root, snapshot, remote, calls, mode, capture = execution
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    server.execute_and_sync(p, lambda *a: None)
    assert not server.State().snapshot['needs_refresh']


def test_reconciliation_rejects_changed_host_without_network_calls(execution):
    server, root, snapshot, remote, calls, mode, capture = execution
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    mode.update(operation='delete', offline=True)
    with pytest.raises(TimeoutError): server.execute_and_sync(p, lambda *a: None)
    before = list(calls)
    server.state.connection.ssh_host = 'different-host.test'
    with pytest.raises(ValueError, match='原下载器'): server.retry_reconciliation(p['id'])
    assert calls == before


def history_api(server, method, path):
    from fastapi.testclient import TestClient
    with TestClient(server.app) as client:
        token = client.get('/api/bootstrap').json()['token']
        return getattr(client, method)(path, headers={'X-Local-Token': token})
