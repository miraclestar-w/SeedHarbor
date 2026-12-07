import json
import pytest
from qbclean.engine import root_paths, discovered_roots, make_plan, file_refs, preflight_tasks
from qbclean.models import Connection, Policy, Selection
from qbclean.remote import scan, dispatch
from qbclean import history
from test_server import context
from test_engine import fixture_snapshot, A, B


def test_manual_scope_controls_future_discovery_and_exclusions():
    snapshot = fixture_snapshot()
    snapshot['torrents'][0]['save_path'] = '/downloads/movies'
    snapshot['torrents'][1]['save_path'] = '/downloads/tv'
    policy = Policy(scan_roots=['/history', '/downloads/movies'], exclude_paths=['/downloads/tv'])
    assert root_paths(snapshot, policy) == ['/downloads/movies', '/history']
    snapshot['torrents'].append({'save_path': '/new', 'download_path': '/unfinished'})
    assert root_paths(snapshot, policy) == ['/downloads/movies', '/history']
    assert '/new' in discovered_roots(snapshot, policy)
    assert root_paths(snapshot, Policy(scan_roots=[])) == []
    assert root_paths(snapshot, Policy(scan_roots=['/data', '/data/sub'], exclude_paths=['/data/sub'])) == ['/data']
    assert root_paths(snapshot, Policy(scan_roots=['/data'], exclude_paths=['/data'])) == []


def test_custom_scope_persists_without_removing_tasks_or_file_refs(context):
    server, client, headers = context
    server.store_snapshot(fixture_snapshot())
    original = server.state.snapshot
    refs = file_refs(original, Policy())[0]
    server.state.plans['old'] = {}
    response = client.post('/api/policy', headers=headers, json={'scan_roots': ['/history//movies/', '/history/movies']})
    assert response.status_code == 200
    assert response.json()['policy']['scan_roots'] == ['/history/movies']
    assert response.json()['paths_changed']
    assert server.state.plans == {} and server.state.snapshot['disk'] is None
    assert server.state.disk_cache is not None
    assert len(server.state.snapshot['torrents']) == 2
    assert file_refs(server.state.snapshot, server.state.policy)[0] == refs
    assert server.State().policy.scan_roots == ['/history/movies']
    assert client.get('/api/scope', headers=headers).json()['roots'] == ['/history/movies']
    assert client.get('/api/data', headers=headers).json()['roots'] == ['/history/movies']


@pytest.mark.parametrize('value', [{'scan_roots':['/']}, {'scan_roots':['relative']}, {'exclude_paths':['/data/../keep']}, {'path_maps':[{'from':'/data'}]}])
def test_invalid_scope_rejected_even_without_snapshot(context, value):
    server, client, headers = context
    assert client.post('/api/policy', headers=headers, json=value).status_code == 400
    assert not (server.DATA / 'policy.json').exists()


def test_empty_scope_blocks_nas_scan(context, monkeypatch):
    server, client, headers = context
    server.state.snapshot = fixture_snapshot()
    server.state.policy = Policy(scan_roots=[])
    monkeypatch.setattr(server, 'start_job', lambda *a: pytest.fail('empty range must not start a scan'))
    assert client.post('/api/disk', headers=headers, json={}).status_code == 400


def test_retained_alias_outside_manual_scope_protects_selected_file(tmp_path):
    root=tmp_path/'scanned';root.mkdir()
    outside=tmp_path/'outside';outside.mkdir()
    (root/'a.mkv').write_bytes(b'video')
    (outside/'b.mkv').symlink_to(root/'a.mkv')
    snapshot=fixture_snapshot(False)
    snapshot['torrents'][0].update(save_path=str(root),content_path=str(root/'a.mkv'))
    snapshot['torrents'][1].update(save_path=str(outside),content_path=str(outside/'b.mkv'))
    snapshot['disk']=scan([str(root)],[])
    policy=Policy(scan_roots=[str(root)])
    requested=[]
    def resolve(paths):
        requested.extend(paths)
        return dispatch({'op':'resolve_refs','paths':paths})['results']
    selection=Selection(hashes=[A],delete_task_files=True)
    plan=make_plan(snapshot,policy,selection,reference_resolver=resolve)
    assert str(outside/'b.mkv') in requested
    assert plan['files']==[]
    assert any(f['path']==str(root/'a.mkv') and B in f['retained_by'] for f in plan['protected_files'])
    assert {t['hash'] for t in preflight_tasks(snapshot,policy,{'files':[{'path':str(root/'a.mkv')}],'hashes':[A]})}=={A,B}


def test_fresh_install_has_no_personal_endpoints_and_does_not_probe(context):
    server, client, headers=context
    connection=client.get('/api/bootstrap').json()['connection']
    assert connection['qb_url']==connection['transmission_url']==connection['ssh_host']==''
    assert client.get('/api/scope',headers=headers).json()=={'roots':[],'discovered':[],'history':[]}
    from qbclean.connection_status import ConnectionStatus
    def fail(*a):pytest.fail('unconfigured connection must not contact network')
    state=ConnectionStatus().check(Connection(),fail,fail)
    assert state['qb']['status']==state['nas']['status']=='disabled'
    assert client.post('/api/connection',headers=headers,json={}).status_code==200
    assert client.post('/api/connection',headers=headers,json={'qb_enabled':True}).status_code==400


def test_history_lists_all_runs_and_enriches_only_confirmed_outcomes(context):
    server,client,headers=context
    old={'plan_id':'old','started':100,'finished':105,'status':'done','removed_tasks':[A],'deleted_files':['/data/a.mkv']}
    recent={'plan_id':'recent','started':200,'status':'error','removed_tasks':[],'deleted_files':[],'error':'文件发生变化'}
    server.save('execution-old.json',old);server.save('execution-recent.json',recent)
    server.save('plan-old.json',{'tasks':[{'hash':A,'name':'电影名称','sites':['a.pt']}], 'files':[{'path':'/data/a.mkv','size':123},{'path':'/data/keep.mkv','size':999}]})
    server.state.report=recent
    rows=client.get('/api/history',headers=headers).json()
    assert [r['id'] for r in rows]==['recent','old']
    result=client.get('/api/history/old',headers=headers).json()
    assert result['removed_tasks'][0]['name']=='电影名称' and result['deleted_bytes']==123
    assert result['planned']['files']==2 and result['summary']['deleted_files']==1
    assert result['raw']==old
    assert client.get('/api/history/missing',headers=headers).status_code==404


def test_history_legacy_missing_plan_and_interrupted_run(tmp_path):
    report={'plan_id':'legacy','started':1,'status':'running','removed_tasks':[A],'deleted_files':['/data/old']}
    assert history.records(tmp_path,report)[0]['status']=='interrupted'
    detail=history.detail(tmp_path,'legacy',report)
    assert detail['deleted_bytes'] is None and detail['planned']['tasks'] is None
    assert detail['removed_tasks'][0]['name']=='旧记录未保存任务名称'
    assert history.detail(tmp_path,'../secret',report) is None
    assert history.detail(tmp_path,'legacy',report,running=True)['summary']['status']=='running'
    (tmp_path/'execution-broken.json').write_text('broken')
    assert len(history.records(tmp_path,report))==1


def test_delete_history_preserves_counters_and_never_touches_nas(context, monkeypatch):
    server,client,headers=context
    record={'plan_id':'delete-me','started':1,'finished':2,'status':'done','removed_tasks':[A],
            'deleted_files':['/nas/movie.mkv'],'removed_directories':['/nas/empty']}
    server.save('execution-delete-me.json',record);server.save('last_report.json',record);server.state.report=record
    server.save('plan-delete-me.json',{'tasks':[{'hash':A,'name':'private movie','sites':[]}],
        'files':[{'path':'/nas/movie.mkv','size':100,'allocated':4096,'nlink':1,'dev':1,'ino':2}]})
    before=client.get('/api/history/stats',headers=headers).json()
    assert before['estimated_reclaim']==4096 and before['removed_tasks']==1
    monkeypatch.setattr(server,'NASClient',lambda *a:pytest.fail('history deletion must be local only'))
    monkeypatch.setattr(server,'downloader_client',lambda *a:pytest.fail('history deletion must not change torrent tasks'))
    server.state.job={'status':'running'}
    assert client.delete('/api/history/delete-me',headers=headers).status_code==409
    server.state.job=None
    assert client.delete('/api/history/delete-me',headers=headers).status_code==200
    assert not (server.DATA/'plan-delete-me.json').exists()
    assert not (server.DATA/'execution-delete-me.json').exists()
    assert not (server.DATA/'last_report.json').exists()
    assert 'private movie' not in (server.DATA/'history-archived-totals.json').read_text()
    assert client.get('/api/history',headers=headers).json()==[]
    assert client.get('/api/history/stats',headers=headers).json()==before
    assert client.delete('/api/history/delete-me',headers=headers).status_code==404


def test_equivalent_scope_reuses_existing_disk_cache():
    from qbclean.cache import disk_scope_matches
    disk={'roots':['/downloads','/excluded'],'excludes':['/excluded'],'files':[]}
    assert disk_scope_matches(disk,['/downloads'],['/excluded'])
    assert not disk_scope_matches(disk,['/downloads','/new'],['/excluded'])
    assert not disk_scope_matches(disk,['/downloads'],[])


def test_sync_restores_same_scope_disk_cache_without_nas_scan(context, monkeypatch):
    import copy
    server,_,_=context
    snapshot=fixture_snapshot();snapshot['disk']['scanned_at']=123;server.store_snapshot(snapshot)
    disk=server.state.disk_cache
    server.state.snapshot={**snapshot,'disk':None}
    class Fake:
        def overview(self):return copy.deepcopy(snapshot)
        def details(self,snap,*a,**k):snap['detail_errors']={}
        def close(self):pass
    monkeypatch.setattr(server,'downloader_client',Fake)
    monkeypatch.setattr(server,'NASClient',lambda *a:pytest.fail('sync must reuse disk without scanning'))
    server.sync_qb(lambda *a:None)
    assert server.state.snapshot['disk'] is disk
