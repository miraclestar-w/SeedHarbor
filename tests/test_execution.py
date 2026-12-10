import copy
import importlib
import time
import pytest
from qbclean.engine import make_plan
from qbclean.models import Policy, Selection
from qbclean.qbit import task_fingerprint, QBClient
from test_engine import fixture_snapshot, A, B, regular_references


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("QBCLEAN_DATA", str(tmp_path))
    from qbclean import server
    importlib.reload(server)
    s = fixture_snapshot(False)
    server.state.snapshot = s
    server.state.policy = Policy()
    deleted = []
    class FakeQB:
        def __init__(self, *_):
            self.current = copy.deepcopy(s["torrents"])
        def overview(self):
            return copy.deepcopy(s)
        def infos(self):
            return copy.deepcopy(self.current)
        def read_files(self, tasks, progress):
            return copy.deepcopy(s["files"])
        def delete_tasks(self, hashes):
            deleted.extend(hashes)
            self.current = [t for t in self.current if t["hash"] not in hashes]
        def close(self):
            pass
    monkeypatch.setattr(server, "QBClient", FakeQB)
    def plan(files=False):
        p = make_plan(s, server.state.policy, Selection(hashes=[A], delete_task_files=files), reference_resolver=regular_references)
        p.update(id="test", task_fingerprint=task_fingerprint(s["torrents"]), reference_digest=server.refs_digest(s, server.state.policy))
        return p
    return server, s, deleted, plan, FakeQB


def test_task_only_execution_never_connects_ssh(env, monkeypatch):
    server, _, deleted, plan, _ = env
    def no_ssh(*a):
        pytest.fail("task-only cleanup must not contact SSH")
    monkeypatch.setattr(server, "NASClient", no_ssh)
    server.execute_plan(plan(), lambda *a: None)
    assert deleted == [A]
    assert server.state.report["removed_tasks"] == [A]
    assert server.state.report["deleted_files"] == []


def test_task_changes_abort_before_first_mutation(env):
    server, snapshot, deleted, plan, _ = env
    p = plan()
    snapshot["torrents"][0]["save_path"] = "/elsewhere"
    with pytest.raises(ValueError, match="变化"):
        server.execute_plan(p, lambda *a: None)
    assert deleted == []


def test_renamed_retained_file_aborts_even_if_task_root_unchanged(env, monkeypatch):
    server, snapshot, deleted, plan, FakeQB = env
    p = plan(True)
    requested = []
    def renamed_files(self, tasks, progress):
        requested.extend(t['hash'] for t in tasks)
        fresh = copy.deepcopy(snapshot['files'])
        # A retained task in the same root now references the selected file.
        fresh[B][0]['name'] = 'a.mkv'
        return fresh
    monkeypatch.setattr(FakeQB, 'read_files', renamed_files)
    with pytest.raises(ValueError, match="引用关系"):
        server.execute_plan(p, lambda *a: None)
    assert deleted == [] and set(requested) == {A, B}
    assert snapshot['files'][B][0]['name'] == 'b.mkv'


def test_file_execution_reuses_unrelated_root_and_checks_target_metadata(env, monkeypatch):
    server, snapshot, removed, plan, FakeQB = env
    c = 'c' * 40
    snapshot['torrents'].append({**snapshot['torrents'][1], 'hash': c, 'save_path': '/other', 'content_path': '/other/c.mkv'})
    snapshot['files'][c] = [{'name': 'c.mkv', 'size': 100}]
    requested, operations = [], []
    def related_files(self, tasks, progress):
        requested.extend(t['hash'] for t in tasks)
        return {t['hash']: copy.deepcopy(snapshot['files'][t['hash']]) for t in tasks}
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request):
            if request["op"] == "resolve_refs":
                return {"results": regular_references(request["paths"])}
            operations.append(request['op'])
            return {'results': [{'ok': True, 'path': f['path']} for f in request['files']]}
    monkeypatch.setattr(FakeQB, 'read_files', related_files)
    monkeypatch.setattr(server, 'NASClient', NAS)
    server.execute_plan(plan(True), lambda *a: None)
    assert set(requested) == {A, B} and removed == [A]
    assert operations == ['check', 'delete']
    assert server.state.report['reference_check'] == {'current_tasks': 3, 'reread_tasks': 2, 'reused_tasks': 1}


def test_file_changed_before_execute_does_not_remove_tasks(env, monkeypatch):
    server, _, deleted, plan, _ = env
    class ChangedNAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request):
            if request["op"] == "resolve_refs":
                return {"results": regular_references(request["paths"])}
            assert request["op"] == "check"
            return {"results": [{"ok": False}]}
    monkeypatch.setattr(server, "NASClient", ChangedNAS)
    with pytest.raises(ValueError, match="文件"):
        server.execute_plan(plan(True), lambda *a: None)
    assert deleted == []


def test_new_iyuu_task_after_removal_stops_file_delete(env, monkeypatch):
    server, snapshot, deleted, plan, FakeQB = env
    operations = []
    class NewTaskQB(FakeQB):
        def delete_tasks(self, hashes):
            super().delete_tasks(hashes)
            self.current.append({**snapshot["torrents"][0], "hash": "c" * 40})
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request):
            if request["op"] == "resolve_refs":
                return {"results": regular_references(request["paths"])}
            operations.append(request["op"])
            return {"results": [{"ok": True}]}
    monkeypatch.setattr(server, "QBClient", NewTaskQB)
    monkeypatch.setattr(server, "NASClient", NAS)
    with pytest.raises(ValueError, match="移除后的"):
        server.execute_plan(plan(True), lambda *a: None)
    assert deleted == [A] and operations == ["check"]


def test_qbit_delete_forces_keep_files():
    from qbclean.models import Connection
    import httpx
    requests = []
    q = QBClient(Connection())
    q.client.close()
    q.client = httpx.Client(base_url="http://test/", transport=httpx.MockTransport(lambda r: (requests.append(r) or httpx.Response(200))))
    q.delete_tasks([A])
    assert b"deleteFiles=false" in requests[0].content
    q.close()


def test_cleanup_persists_remaining_tasks_instead_of_clearing_snapshot(env):
    server, _, _, plan, _ = env
    server.execute_plan(plan(), lambda *a: None)
    restarted = server.State()
    assert [t['hash'] for t in restarted.snapshot['torrents']] == [B]
    assert B in restarted.snapshot['files']
    assert restarted.snapshot['needs_refresh'] is True


def test_cleanup_automatically_syncs_current_tasks_and_preserves_disk_cache(env, monkeypatch):
    from qbclean.torrent_reader import TorrentReader
    server, snapshot, removed, plan, FakeQB = env
    remote = copy.deepcopy(snapshot)
    snapshot['disk']['scanned_at'] = 123
    class LiveQB(FakeQB, TorrentReader):
        def __init__(self, *_): self.current = copy.deepcopy(remote['torrents'])
        def overview(self): return copy.deepcopy(remote)
        def delete_tasks(self, hashes):
            super().delete_tasks(hashes)
            remote['torrents'] = copy.deepcopy(self.current)
            remote['trackers'] = [t for t in remote['trackers'] if not set(t['hashes']).intersection(hashes)]
        def files(self, h): return snapshot['files'][h]
        def trackers(self, h): return []
    monkeypatch.setattr(server, 'QBClient', LiveQB)
    monkeypatch.setattr(server, 'NASClient', lambda *a: pytest.fail('automatic downloader sync must not scan NAS'))
    messages = []
    server.execute_and_sync(plan(), lambda *args: messages.append(args[-1]))
    assert removed == [A] and [t['hash'] for t in server.state.snapshot['torrents']] == [B]
    assert not server.state.snapshot['needs_refresh']
    assert server.state.snapshot['disk']['scanned_at'] == 123
    assert server.state.report['auto_sync']['status'] == 'done'
    assert any('自动同步' in message for message in messages)
    assert server.State().report['auto_sync']['status'] == 'done'


def test_failed_automatic_sync_does_not_relabel_successful_deletion(env, monkeypatch):
    server, _, removed, plan, _ = env
    def offline(*args, **kwargs): raise RuntimeError('下载器离线')
    monkeypatch.setattr(server, 'sync_qb', offline)
    server.execute_and_sync(plan(), lambda *args: None)
    assert removed == [A] and server.state.report['status'] == 'done'
    assert server.state.report['auto_sync']['status'] == 'error'
    assert server.state.snapshot['needs_refresh']
    assert '自动同步未完成' in server.state.snapshot['refresh_reason']


def test_automatic_sync_keeps_original_cleanup_failure(env, monkeypatch):
    server, snapshot, removed, plan, _ = env
    p = plan()
    snapshot['torrents'][0]['save_path'] = '/moved'
    sync_calls = []
    monkeypatch.setattr(server, 'sync_qb', lambda *a: sync_calls.append(True))
    with pytest.raises(ValueError, match='变化'):
        server.execute_and_sync(p, lambda *a: None)
    assert sync_calls == [True] and not removed
    assert server.state.report['status'] == 'error'


def test_task_only_does_not_reread_qb_file_details(env, monkeypatch):
    server, _, _, plan, FakeQB = env
    monkeypatch.setattr(FakeQB, 'read_files', lambda *a: pytest.fail('no data deletion needs no file detail requests'))
    server.execute_plan(plan(), lambda *a: None)
    assert server.state.report['reference_check']['reread_tasks'] == 0


def test_direct_execution_cannot_bypass_protected_confirmation(env):
    server, s, removed, _, _ = env
    from qbclean.models import SiteRule
    server.state.policy.sites['a.pt'] = SiteRule(mode='keep')
    p = make_plan(s, server.state.policy, Selection(hashes=[A], allow_protected=True))
    p.update(id='override', task_fingerprint=task_fingerprint(s['torrents']), reference_digest=server.refs_digest(s, server.state.policy))
    with pytest.raises(ValueError, match='额外确认'):
        server.execute_plan(p, lambda *a: None)
    assert removed == []
    server.execute_plan(p, lambda *a: None, confirm_protected=True)
    assert removed == [A] and server.state.policy.sites['a.pt'].mode == 'keep'


@pytest.mark.parametrize('client', ['qb', 'transmission'])
@pytest.mark.parametrize('shared', [False, True])
def test_protected_cleanup_allows_retained_download_progress_through_every_batch(env, monkeypatch, client, shared):
    from qbclean.models import SiteRule
    server, snapshot, removed, _, FakeQB = env
    active = 'tr:' + B if client == 'transmission' else B
    snapshot['torrents'][1].update(hash=active, client_id=client, state='downloading', progress=.2)
    snapshot['files'][active] = snapshot['files'].pop(B)
    if shared:
        snapshot['files'][active].append(copy.deepcopy(snapshot['files'][A][0]))
    snapshot['trackers'][1]['hashes'] = [active]
    server.state.policy.sites['a.pt'] = SiteRule(mode='keep')
    # Two deletion batches exercise checks both before and after the first write.
    for i in range(17):
        name = f'part-{i}.mkv'
        snapshot['files'][A].append({'name': name, 'size': 100})
        snapshot['disk']['files'].append({**snapshot['disk']['files'][0], 'path': '/data/' + name, 'ino': 100 + i})
    reads, operations, checks = [], [], []
    class ActiveQB(FakeQB):
        def overview(self):
            result = super().overview()
            result['torrents'][1]['progress'] += .01
            return result
        def infos(self):
            task = next(t for t in self.current if t['hash'] == active)
            task['progress'] += .01
            checks.append(task['progress'])
            return super().infos()
        def read_files(self, tasks, progress):
            reads.extend(t['hash'] for t in tasks)
            return super().read_files(tasks, progress)
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request):
            if request["op"] == "resolve_refs":
                return {"results": regular_references(request["paths"])}
            operations.append(request['op'])
            assert request['op'] in ('check', 'delete')
            assert all(f['path'] != '/data/b.mkv' for f in request['files'])
            if shared: assert all(f['path'] != '/data/a.mkv' for f in request['files'])
            return {'results': [{'ok': True, 'path': f['path']} for f in request['files']]}
    monkeypatch.setattr(server, 'DELETE_BATCH_SIZE', 16)
    monkeypatch.setattr(server, 'QBClient', ActiveQB)
    monkeypatch.setattr(server, 'NASClient', NAS)
    p = server.plan(Selection(hashes=[A], delete_task_files=True, allow_protected=True))
    server.execute_plan(p, lambda *a: None, confirm_protected=True)
    assert server.state.report['status'] == 'done'
    assert removed == [A] and set(reads) == {A, active}
    assert len(server.state.report['deleted_files']) == (17 if shared else 18)
    assert server.state.report['overridden_tasks'][0]['hash'] == A
    assert operations == ['check', 'delete', 'delete'] and len(checks) == 5
    assert server.state.policy.sites['a.pt'].mode == 'keep'


@pytest.mark.parametrize('change', ['completion', 'selected_incomplete', 'moving', 'checking', 'metaDL',
                                    'save_path', 'content_path', 'download_path', 'name', 'size', 'edit_date',
                                    'added', 'removed'])
def test_execution_still_blocks_reference_or_completion_changes_before_removal(env, change):
    server, snapshot, removed, plan, _ = env
    snapshot['torrents'][1].update(state='downloading', progress=.2)
    p = plan(True)
    task = snapshot['torrents'][1]
    if change == 'completion': task['progress'] = 1
    elif change == 'selected_incomplete': snapshot['torrents'][0]['progress'] = .9
    elif change in ('moving', 'checking', 'metaDL'): task['state'] = change
    elif change in ('size', 'edit_date'): task[change] = task.get(change, 0) + 1
    elif change == 'added': snapshot['torrents'].append({**task, 'hash': 'c' * 40})
    elif change == 'removed': snapshot['torrents'].pop()
    else: task[change] = '/changed'
    with pytest.raises(ValueError, match='变化'):
        server.execute_plan(p, lambda *a: None)
    assert not removed and not server.state.report['deleted_files']


def test_retained_download_completing_between_batches_stops_next_file_deletion(env, monkeypatch):
    server, snapshot, removed, plan, FakeQB = env
    snapshot['torrents'][1].update(state='downloading', progress=.2)
    for i in range(17):
        name = f'part-{i}.mkv'
        snapshot['files'][A].append({'name': name, 'size': 100})
        snapshot['disk']['files'].append({**snapshot['disk']['files'][0], 'path': '/data/' + name, 'ino': 100 + i})
    operations, clients = [], []
    class ActiveQB(FakeQB):
        def __init__(self, *_):
            super().__init__()
            clients.append(self)
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request):
            if request["op"] == "resolve_refs":
                return {"results": regular_references(request["paths"])}
            operations.append(request['op'])
            if request['op'] == 'delete': clients[0].current[0]['progress'] = 1
            return {'results': [{'ok': True, 'path': f['path']} for f in request['files']]}
    monkeypatch.setattr(server, 'DELETE_BATCH_SIZE', 16)
    monkeypatch.setattr(server, 'QBClient', ActiveQB)
    monkeypatch.setattr(server, 'NASClient', NAS)
    with pytest.raises(ValueError, match='停止后续文件删除'):
        server.execute_plan(plan(True), lambda *a: None)
    assert removed == [A] and operations == ['check', 'delete']
    assert len(server.state.report['deleted_files']) == 16
