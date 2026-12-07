import threading

import pytest

from qbclean import disk_scope
from qbclean.models import Policy, Selection
from qbclean.engine import analyze, make_plan
from qbclean.remote import scan
from test_server import context
from test_engine import fixture_snapshot, A, B


def test_expanding_scope_scans_only_new_roots_and_reenabled_holes():
    disk = {'roots': ['/media/kept'], 'excludes': ['/media/kept/private']}
    requests = disk_scope.additions(disk, ['/media'], ['/media/kept/private/secret'])
    assert requests == [
        {'roots': ['/media'], 'excludes': ['/media/kept']},
        {'roots': ['/media/kept/private'], 'excludes': ['/media/kept/private/secret']}]
    assert disk_scope.additions(disk, ['/media/kept/sub'], []) == []
    assert disk_scope.additions(disk, ['/new'], []) == [{'roots': ['/new'], 'excludes': ['/media/kept']}]


@pytest.mark.parametrize('new_roots,new_excludes', [
    (['/data','/music'], []), (['/'], []), (['/data/a'], []),
    (['/data'], ['/data/a/secret']), (['/data/a/secret'], []), ([], []),
    (['/data'], ['/data']), (['/data/b'], ['/data/b/file'])])
def test_additions_exactly_cover_new_paths_without_rewalking_measured_files(new_roots,new_excludes):
    disk={'roots':['/data/a','/data/b'], 'excludes':['/data/a/secret','/data/b/private']}
    requests=disk_scope.additions(disk,new_roots,new_excludes)
    paths=['/data/a/movie','/data/a/secret/movie','/data/b/movie','/data/b/private/movie','/data/b/file','/data/c/movie','/music/a','/other/a']
    def included(path,roots,excludes):
        return any(disk_scope.within(path,r) for r in roots) and not any(disk_scope.within(path,e) for e in excludes)
    for path in paths:
        wanted=included(path,new_roots,new_excludes) and not included(path,disk['roots'],disk['excludes'])
        hits=sum(included(path,r['roots'],r['excludes']) for r in requests)
        assert hits==int(wanted),(path,requests)


def test_new_scan_keeps_old_occupancy_and_does_not_relabel_masked_subtrees_as_unreadable(tmp_path):
    old=tmp_path/'old';old.mkdir();(old/'movie.mkv').write_bytes(b'film')
    hidden=old/'hidden';hidden.mkdir();(hidden/'extra.mkv').write_bytes(b'extra')
    snapshot=scan([str(old)],[str(hidden)])
    snapshot['scanned_at']=123
    new=tmp_path/'new';new.mkdir();(new/'other.mkv').write_bytes(b'other')
    requests=disk_scope.additions(snapshot,[str(tmp_path)],[])
    partial=disk_scope.project(snapshot,[str(tmp_path)],[])
    assert partial['roots']==[str(old)] and partial['excludes']==[str(hidden)]
    result=disk_scope.extend(snapshot,[str(tmp_path)],[],[(r,scan(**r)) for r in requests])
    assert {f['path'] for f in result['files']}=={str(old/'movie.mkv'),str(hidden/'extra.mkv'),str(new/'other.mkv')}
    assert str(old) not in result['skipped'] and str(hidden) not in result['skipped']
    assert result['scanned_at']==123 and result['scope_updated_at']>123
    assert result['sync_stats']['checked']==2
    shrunk=disk_scope.project(result,[str(tmp_path)],[str(old)])
    assert [f['path'] for f in shrunk['files']]==[str(new/'other.mkv')]


def test_policy_auto_scan_returns_progress_retains_old_statistics_and_finishes(context,monkeypatch):
    server,client,headers=context
    snapshot=fixture_snapshot();server.store_snapshot(snapshot)
    server.state.connection.ssh_host='nas.test'
    began,finish=threading.Event(),threading.Event()
    calls=[]
    class NAS:
        def __init__(self,*a):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def run(self,request):
            calls.append(request);began.set();assert finish.wait(5)
            return {'files':[], 'directories':[], 'errors':[], 'skipped':[], 'roots':request['roots'],'excludes':request['excludes']}
    monkeypatch.setattr(server,'NASClient',NAS)
    response=client.post('/api/policy',headers=headers,json={'extra_roots':['/music']}).json()
    try:
        assert response['scope_job']['status']=='running' and began.wait(2)
        partial=client.get('/api/data',headers=headers).json()
        assert partial['disk_scanned'] and partial['sites'][0]['storage']['allocated']==4096
        assert partial['cache']['disk_scope_pending']==['/music']
        assert client.post('/api/plan',headers=headers,json=Selection().model_dump()).status_code==409
        assert server.State().snapshot['disk']['files']==snapshot['disk']['files']
    finally:
        finish.set()
    for _ in range(100):
        if server.state.job['status']!='running':break
        threading.Event().wait(.01)
    assert server.state.job['status']=='done'
    assert calls==[{'op':'scan','roots':['/music'],'excludes':['/data']}]
    assert not server.state.snapshot['disk_scope_pending']
    assert server.state.snapshot['disk']['roots']==['/data','/music']


def test_scope_scan_failure_preserves_old_values_and_retry_targets_only_addition(context,monkeypatch):
    server,client,headers=context
    server.store_snapshot(fixture_snapshot())
    value=client.post('/api/policy',headers=headers,json={'extra_roots':['/music']}).json()
    assert value['scope_warning']
    class Offline:
        def __init__(self,*a):pass
        def __enter__(self):raise RuntimeError('SSH unavailable')
        def __exit__(self,*a):pass
    monkeypatch.setattr(server,'NASClient',Offline)
    with pytest.raises(RuntimeError):server.sync_scope(lambda *a:None)
    view=server.data()
    assert view['sites'][0]['storage']['allocated']==4096
    assert view['cache']['disk_scope_pending']==['/music']
    assert disk_scope.additions(server.state.disk_cache,view['roots'],[])==[{'roots':['/music'],'excludes':['/data']}]


def test_partial_scope_keeps_unknown_references_protected():
    snapshot=fixture_snapshot()
    snapshot['disk'].update(roots=['/data'],excludes=[])
    snapshot['torrents'][1].update(save_path='/music',content_path='/music/movie.mkv')
    policy=Policy(extra_roots=['/music'],include_cross_seed=True)
    snapshot['disk']=disk_scope.project(snapshot['disk'],['/data','/music'],[])
    view=analyze(snapshot,policy)
    assert next(s for s in view['sites'] if s['id']=='b.pt')['storage_coverage']['unmeasured']==1
    with pytest.raises(ValueError,match='实际文件'):
        make_plan(snapshot,policy,Selection(hashes=[A],delete_task_files=True))
    assert not make_plan(snapshot,policy,Selection(hashes=[A],delete_task_files=True),
        reference_resolver=lambda paths:[{'path':p,'status':'file','target':'/data/movie.mkv'} for p in paths])['files']


def test_station_rule_save_never_starts_scope_scan(context,monkeypatch):
    server,client,headers=context
    server.store_snapshot(fixture_snapshot())
    client.post('/api/policy',headers=headers,json={'extra_roots':['/music']})
    server.state.connection.ssh_host='nas.test'
    monkeypatch.setattr(server,'start_job',lambda *a,**k:pytest.fail('station rule save must not scan NAS'))
    value=server.state.policy.model_dump();value['aliases']={'a.pt':'站甲'}
    response=client.post('/api/policy',headers=headers,json=value)
    assert response.status_code==200 and response.json()['scope_job'] is None
    assert server.state.snapshot['disk_scope_pending']==['/music']


def test_scope_read_errors_preserve_old_files_and_mark_new_references_unreadable(context,monkeypatch):
    server,client,headers=context
    snapshot=fixture_snapshot();server.store_snapshot(snapshot)
    client.post('/api/policy',headers=headers,json={'extra_roots':['/music']})
    class NAS:
        def __init__(self,*a):pass
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def run(self,request):return {'files':[], 'errors':[{'path':'/music','reason':'PermissionError'}]}
    monkeypatch.setattr(server,'NASClient',NAS)
    with pytest.raises(ValueError,match='部分未读完'):server.sync_scope(lambda *a:None)
    assert server.state.snapshot['disk']['files']==snapshot['disk']['files']
    assert server.data()['disk_errors']==[{'path':'/music','reason':'PermissionError'}]


@pytest.mark.parametrize('restart', [False, True])
def test_confirmed_deletion_cannot_reappear_when_hidden_scope_is_restored(context, restart):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    path = server.state.snapshot['disk']['files'][0]['path']
    client.post('/api/policy', headers=headers, json={'scan_roots': ['/unmeasured']})
    assert server.state.snapshot['disk'] is None
    report = {'plan_id': 'scope-cleanup', 'removed_tasks': [], 'deleted_files': [path],
              'scope': server.cleanup_scope(), 'operations': [{'kind': 'files', 'pending': []}]}
    server.checkpoint_report(report)
    if restart:
        server.state = server.State()
        headers = {'X-Local-Token': server.state.token}
    else:
        server.store_cleanup(report)
    assert path not in {f['path'] for f in server.state.disk_cache['files']}
    response = client.post('/api/policy', headers=headers, json={'scan_roots': ['/data']})
    assert response.status_code == 200
    assert path not in {f['path'] for f in server.state.snapshot['disk']['files']}
