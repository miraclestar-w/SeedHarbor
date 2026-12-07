import copy
import json

from qbclean.models import Connection, Policy
from qbclean.settings_transfer import export_settings
from test_server import context
from test_engine import fixture_snapshot


def upload(client, headers, bundle, sections):
    return client.post('/api/settings/import/preview', headers=headers, json={'bundle': bundle, 'sections': sections})


def test_export_omits_secrets_and_directories_by_default_and_roundtrips(context):
    server, client, headers = context
    server.state.connection = Connection(qb_url='http://private', qb_password='secret', ssh_key='/private/key')
    server.state.policy = Policy(scan_roots=['/private/data'])
    output = client.get('/api/settings/export', headers=headers)
    assert 'secret' not in output.text and '/private' not in output.text and 'connection' not in output.text
    assert 'directories' not in output.json()['sections']
    bundle = client.get('/api/settings/export?include_directories=true', headers=headers).json()
    assert bundle['sections']['directories']['scan_roots'] == ['/private/data']
    preview = upload(client, headers, bundle, list(bundle['sections']))
    assert preview.status_code == 200, preview.text
    assert preview.json()['changes'] == []


def test_preview_is_readonly_apply_is_confirmed_one_time_and_restores_after_restart(context):
    server, client, headers = context
    server.state.snapshot = fixture_snapshot()
    server.state.connection.qb_password = 'memory-password'
    before = copy.deepcopy(server.state.snapshot)
    bundle = export_settings(server.state)
    bundle['sections']['stations']['resource_keep_sites'] = ['a.pt']
    bundle['sections']['profiles']['groups']['custom'] = [{'id':'custom:mine', 'label':'我的主力', 'color':'gold'}]
    bundle['sections']['profiles']['groups']['order'].insert(0, 'custom:mine')
    bundle['sections']['profiles']['sites']['a.pt'] = {'group':'custom:mine', 'note':'keep'}
    bundle['sections']['presets'] = [{'id':'a'*32, 'name':'主力', 'filters':{'keep_sites':['a.pt']}}]
    response = upload(client, headers, bundle, ['stations','profiles','presets'])
    assert response.status_code == 200, response.text
    assert not server.state.policy.resource_keep_sites and server.state.snapshot == before
    ident = response.json()['id']
    assert client.post('/api/settings/import/apply', headers=headers, json={'id':ident,'confirmation':'yes'}).status_code == 400
    server.state.plans = {'old':{}}
    result = client.post('/api/settings/import/apply', headers=headers, json={'id':ident,'confirmation':'确认导入'})
    assert result.status_code == 200, result.text
    assert server.state.connection.qb_password == 'memory-password'
    assert server.state.snapshot == before and not server.state.plans
    assert server.state.policy.resource_keep_sites == ['a.pt']
    assert server.State().site_profiles['a.pt']['group'] == 'custom:mine'
    assert client.post('/api/settings/import/apply', headers=headers, json={'id':ident,'confirmation':'确认导入'}).status_code == 400


def test_changed_config_and_busy_job_block_stale_import(context):
    server, client, headers = context
    bundle = export_settings(server.state)
    bundle['sections']['stations']['resource_keep_sites'] = ['one']
    ident = upload(client, headers, bundle, ['stations']).json()['id']
    server.state.policy.resource_keep_sites = ['two']
    assert client.post('/api/settings/import/apply',headers=headers,json={'id':ident,'confirmation':'确认导入'}).status_code == 409
    server.state.job = {'status':'running'}
    assert upload(client,headers,bundle,['stations']).status_code == 409


def test_directory_import_preserves_cache_and_does_not_start_scan(context, monkeypatch):
    server, client, headers = context
    server.state.snapshot = fixture_snapshot()
    server.state.disk_cache = copy.deepcopy(server.state.snapshot['disk'])
    server.state.disk_cache.update(roots=['/data'], excludes=[])
    bundle = export_settings(server.state)
    bundle['sections']['directories']['scan_roots'] = ['/data', '/new']
    monkeypatch.setattr(server, 'NASClient', lambda *_: (_ for _ in ()).throw(AssertionError('no network')))
    response = upload(client, headers, bundle, ['directories'])
    assert response.status_code == 200, response.text
    result = client.post('/api/settings/import/apply', headers=headers, json={'id':response.json()['id'],'confirmation':'确认导入'})
    assert result.status_code == 200 and result.json()['paths_changed']
    assert server.state.job is None
    assert server.state.snapshot['disk_scope_pending'] == ['/new']
    assert len(server.state.snapshot['disk']['files']) == 2


def test_import_rejects_connection_payload_path_traversal_and_large_body(context):
    server, client, headers = context
    bundle = export_settings(server.state)
    bundle['connection'] = {'qb_password':'sensitive-value'}
    response = upload(client,headers,bundle,['stations'])
    assert response.status_code == 400 and 'sensitive-value' not in response.text
    bundle.pop('connection')
    bundle['sections']['directories']['scan_roots'] = ['/data/../etc']
    assert upload(client,headers,bundle,['directories']).status_code == 400
    assert client.post('/api/settings/import/preview',headers=headers,content=b' '* (2*1024*1024+1)).status_code == 413


def test_import_journal_recovers_all_files_after_interrupted_write(context, monkeypatch):
    server, client, headers = context
    bundle = export_settings(server.state)
    bundle['sections']['stations']['resource_keep_sites'] = ['restored']
    ident = upload(client,headers,bundle,['stations']).json()['id']
    original = server.save
    def fail(name, value, **kwargs):
        if name == 'site-profiles.json':
            raise OSError('disk interrupted')
        return original(name,value,**kwargs)
    monkeypatch.setattr(server, 'save', fail)
    try:
        client.post('/api/settings/import/apply',headers=headers,json={'id':ident,'confirmation':'确认导入'})
    except OSError:
        pass
    assert (server.DATA/'settings-import.pending.json').exists()
    assert client.post('/api/refresh',headers=headers,json={}).status_code == 409
    assert client.post('/api/filter-presets',headers=headers,json={'name':'blocked','filters':{}}).status_code == 409
    monkeypatch.setattr(server, 'save', original)
    restarted = server.State()
    assert restarted.policy.resource_keep_sites == ['restored']
    assert not (server.DATA/'settings-import.pending.json').exists()


def test_malformed_selection_and_preview_id_return_actionable_errors(context):
    server, client, headers = context
    bundle = export_settings(server.state)
    for selected in (None, 'stations', [[]], ['stations', 'stations']):
        assert upload(client,headers,bundle,selected).status_code == 400
    assert client.post('/api/settings/import/apply',headers=headers,json={'id':[],'confirmation':'确认导入'}).status_code == 400
