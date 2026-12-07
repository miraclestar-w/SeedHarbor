import copy

import pytest

from qbclean import directory_ledger as ledger
from qbclean.models import Connection, Policy
from test_engine import fixture_snapshot, A, B
from test_server import context


def test_directories_survive_task_removal_restart_without_expanding_scope(context, monkeypatch):
    server, client, headers = context
    snapshot = fixture_snapshot()
    snapshot['captured_at'] = 100
    snapshot['torrents'][0]['save_path'] = '/old'
    snapshot['torrents'][0]['download_path'] = '/temporary'
    server.store_snapshot(snapshot)
    snapshot = copy.deepcopy(snapshot)
    snapshot['captured_at'] = 200
    snapshot['torrents'] = snapshot['torrents'][1:]
    server.store_snapshot(snapshot)
    monkeypatch.setattr(server, 'NASClient', lambda *a: pytest.fail('ledger must not read NAS'))
    scope = client.get('/api/scope', headers=headers).json()
    assert scope['roots'] == ['/data']
    rows = {r['path']: r for r in scope['history']}
    assert rows['/old']['status'] == 'historical'
    assert rows['/old']['first_seen'] == rows['/old']['last_seen'] == 100
    assert rows['/temporary']['roles'] == ['download_path']
    assert rows['/data']['task_count'] == 1 and rows['/data']['last_seen'] == 200
    assert server.State().directory_ledger == server.state.directory_ledger
    assert client.delete('/api/scope/history/'+rows['/data']['id'], headers=headers).status_code == 400
    assert client.delete('/api/scope/history/'+rows['/old']['id'], headers=headers).status_code == 200
    assert server.State().directory_ledger == server.state.directory_ledger
    assert '/old' not in {r['path'] for r in client.get('/api/scope', headers=headers).json()['history']}
    assert server.state.snapshot['torrents'] == snapshot['torrents']
    assert client.get('/api/scope', headers=headers).json()['roots'] == ['/data']


def test_ledger_merges_qb_tr_paths_and_tracks_mapping_exclusions():
    connection = Connection(qb_url='http://qb', transmission_enabled=True, transmission_url='http://tr', ssh_host='nas-a')
    snapshot = fixture_snapshot()
    snapshot['torrents'][1].update(hash='tr:'+B, client_id='transmission')
    entries = ledger.record({}, snapshot, connection)
    policy = Policy(path_maps=[{'from':'/data', 'to':'/nas/data'}], exclude_paths=['/nas/data'])
    row, = ledger.view(entries, snapshot, connection, policy)
    assert row['clients'] == ['qb', 'transmission'] and row['task_count'] == 2
    assert row['path'] == '/nas/data' and row['source_paths'] == ['/data']
    assert row['excluded'] and not row['in_scope']
    changed = connection.model_copy(update={'ssh_host':'nas-b'})
    assert ledger.view(entries, snapshot, changed, policy) == []
    changed = connection.model_copy(update={'qb_url':'http://other-qb', 'transmission_enabled':False})
    empty = {**snapshot, 'torrents':[]}
    row, = ledger.view(entries, empty, changed, policy)
    assert row['previous_source'] and row['status'] == 'historical'


def test_stale_or_demo_snapshot_never_adds_paths_or_claims_unused_directories():
    snapshot = fixture_snapshot()
    connection = Connection(ssh_host='nas')
    entries = ledger.record({}, snapshot, connection)
    snapshot.update(needs_refresh=True)
    snapshot['torrents'][0]['save_path'] = '/not-confirmed'
    assert ledger.record(entries, snapshot, connection) == entries
    row, = ledger.view(entries, snapshot, connection, Policy())
    assert row['status'] == 'unverified'
    with pytest.raises(ValueError, match='同步'):
        ledger.forget(entries, row['id'], snapshot, connection, Policy())
    assert ledger.record({}, {**snapshot, 'demo':True}, connection) == {}


def test_existing_snapshot_bootstraps_ledger_and_old_observations_do_not_regress(context):
    server, _, _ = context
    snapshot = fixture_snapshot()
    snapshot['captured_at'] = 100
    server.save('snapshot.json', snapshot)
    restarted = server.State()
    assert len(restarted.directory_ledger) == 1
    later = {**snapshot, 'captured_at':200}
    entries = ledger.record(restarted.directory_ledger, later, restarted.connection)
    entries = ledger.record(entries, snapshot, restarted.connection)
    row, = ledger.view(entries, snapshot, restarted.connection, restarted.policy)
    assert (row['first_seen'], row['last_seen']) == (100, 200)
