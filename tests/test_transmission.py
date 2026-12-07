import copy
import json

import httpx
import pytest

from qbclean.models import Connection, Policy, Selection
from qbclean.transmission import TransmissionClient, rpc_url, normalized
from qbclean.downloaders import DownloaderFleet
from qbclean.engine import analyze, file_refs, make_plan
from qbclean.qbit import task_fingerprint

H = 'a' * 40
I = 'tr:' + H


def record():
    return {'hashString': H, 'name': 'Display title', 'downloadDir': '/data', 'totalSize': 100,
            'sizeWhenDone': 100, 'percentDone': 1, 'metadataPercentComplete': 1, 'status': 6,
            'error': 0, 'errorString': '', 'uploadedEver': 500, 'downloadedEver': 100,
            'uploadRatio': 5, 'rateUpload': 0, 'rateDownload': 0, 'addedDate': 100,
            'doneDate': 200, 'activityDate': 300, 'secondsSeeding': 10000000, 'editDate': 400,
            'labels': ['站点/测试', '保种'], 'trackers': [{'announce': 'https://tracker.test/secret-passkey/announce'}],
            'files': [{'name': 'Actual/file.mkv', 'length': 100, 'bytesCompleted': 100}],
            'fileStats': [{'wanted': True, 'bytesCompleted': 100, 'priority': 0}],
            'trackerStats': [{'announce': 'https://tracker.test/secret-passkey/announce', 'hasAnnounced': True,
                              'lastAnnounceSucceeded': False, 'lastAnnounceResult': 'unregistered torrent https://tracker.test/secret',
                              'seederCount': 2, 'leecherCount': 1}]}


def mocked(modern=False, rows=None):
    calls = []
    rows = [record()] if rows is None else rows
    def transport(request):
        payload = json.loads(request.content)
        calls.append(payload)
        if request.headers.get('X-Transmission-Session-Id') != 'session':
            return httpx.Response(409, headers={'X-Transmission-Session-Id': 'session', **({'X-Transmission-Rpc-Version': '6.0.0'} if modern else {})})
        method = payload['method'].replace('_', '-')
        if method == 'session-get':
            result = {'version': '4.1.0' if modern else '3.00', 'rpc-version': 18 if modern else 16,
                      'incomplete-dir-enabled': True, 'incomplete-dir': '/incomplete', 'rename-partial-files': True, 'config-dir': '/config/transmission'}
        elif method == 'torrent-get':
            result = {'torrents': copy.deepcopy(rows)}
        elif method == 'torrent-remove':
            result = {}
        else:
            raise AssertionError(method)
        return httpx.Response(200, json={'jsonrpc': '2.0', 'id': 1, 'result': normalized(result)} if modern else {'result': 'success', 'arguments': result})
    client = TransmissionClient(Connection(transmission_enabled=True,transmission_url='http://test/transmission/rpc'))
    client.client.close()
    client.client = httpx.Client(transport=httpx.MockTransport(transport))
    return client, calls


@pytest.mark.parametrize('modern', [False, True])
def test_rpc_sessions_snapshot_and_safe_delete(modern):
    client, calls = mocked(modern)
    try:
        snapshot = client.overview()
        task = snapshot['torrents'][0]
        assert task['hash'] == I and task['infohash_v1'] == H
        assert task['content_path'] == '' and task['download_path'] == '/incomplete'
        assert task['seeding_time'] == 10000000 and task['tags'] == ['站点/测试', '保种']
        assert task['ratio'] == 5 and task['state'] == 'uploading'
        assert 'secret-passkey' not in json.dumps(snapshot)
        assert snapshot['protected_paths'] == ['/config/transmission']
        snapshot['files'] = {I: client.files(I)}
        refs, errors = file_refs(snapshot, Policy())
        assert not errors and refs['/data/Actual/file.mkv'] == {I}
        assert refs['/data/Actual/file.mkv.part'] == {I} and refs['/incomplete/Actual/file.mkv.part'] == {I}
        assert '/data/Display title' not in refs
        trackers = client.trackers(I)
        assert trackers[0]['status'] == 4 and 'https://' not in trackers[0]['message']
        client.delete_tasks([I])
        write = calls[-1]
        assert write['method'] == ('torrent_remove' if modern else 'torrent-remove')
        args = write['params' if modern else 'arguments']
        assert args['ids'] == [H] and args['delete_local_data' if modern else 'delete-local-data'] is False
        before = len(calls)
        for invalid in ([], [H], ['tr:all'], [I, 'bad']):
            with pytest.raises(ValueError): client.delete_tasks(invalid)
        assert len(calls) == before
        if modern:
            assert calls[1]['jsonrpc'] == '2.0'
            assert 'hash_string' in next(c['params']['fields'] for c in calls if c['method'] == 'torrent_get')
    finally:
        client.close()


def test_auth_and_errors_never_expose_secrets_or_retry_ambiguous_delete():
    client, _ = mocked()
    client.login()
    requests = []
    def failure(request):
        requests.append(request)
        return httpx.Response(500, text='secret-passkey')
    client.client.close()
    client.client = httpx.Client(transport=httpx.MockTransport(failure))
    with pytest.raises(RuntimeError, match='HTTP 500') as exc:
        client.delete_tasks([I])
    assert 'secret' not in str(exc.value) and len(requests) == 1
    client.close()


def test_auth_error_and_invalid_rpc_page():
    for status, body in [(401, ''), (200, '<html>Login</html>')]:
        client = TransmissionClient(Connection(transmission_url='http://test/transmission/rpc'))
        client.client.close()
        client.client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, text=body)))
        with pytest.raises(RuntimeError): client.login()
        client.close()


def test_unknown_states_and_undefined_ratio_cannot_be_low_return():
    client, _ = mocked()
    client.login()
    row = normalized(record())
    for status, expected in [(1, 'checkingQueued'), (2, 'checking'), (99, 'checkingUnknown')]:
        assert client.task({**row, 'status': status})['state'] == expected
    assert client.task({**row, 'metadata_percent_complete': .5})['state'] == 'metaDL'
    assert client.task({**row, 'upload_ratio': -2})['ratio'] >= 1e12
    snapshot = client.overview()
    snapshot['torrents'][0].update(ratio=-1, uploaded=0, size=10**12)
    snapshot['files'] = {I: client.files(I)}
    snapshot['files_complete'] = True
    groups = analyze(snapshot, Policy())['tasks'][0]['groups']
    assert 'cumulative' not in groups and 'large' not in groups
    client.close()


def test_missing_tasks_and_file_stats_stop_reference_reads():
    client, _ = mocked(rows=[])
    with pytest.raises(RuntimeError): client.files(I)
    client.close()
    row = record();row['fileStats'] = []
    client, _ = mocked(rows=[row])
    with pytest.raises(RuntimeError): client.files(I)
    client.close()


def test_webui_url_and_edit_date_fingerprint():
    assert rpc_url('http://nas:9091/transmission/web/') == 'http://nas:9091/transmission/rpc'
    assert rpc_url('https://nas/custom/web/') == 'https://nas/custom/rpc'
    assert rpc_url('http://nas:9091') == 'http://nas:9091/transmission/rpc'
    assert rpc_url('http://nas:9091/custom/rpc') == 'http://nas:9091/custom/rpc'
    task = {'hash': I, 'edit_date': 1}
    assert task_fingerprint([task]) != task_fingerprint([{**task, 'edit_date': 2}])


def fleet_fixture():
    from test_engine import fixture_snapshot, A
    qb = fixture_snapshot(False)
    qb['torrents'] = [qb['torrents'][0]]
    qb['torrents'][0].update(infohash_v1=A, client_id='qb')
    tr = copy.deepcopy(qb)
    tr_id = 'tr:' + A
    tr['version'] = 'Transmission 4.0.6'
    tr['torrents'][0].update(hash=tr_id, infohash_v1=A, client_id='transmission')
    tr['files'] = {tr_id: qb['files'][A]}
    tr['trackers'] = [{**t, 'hashes': [tr_id]} for t in qb['trackers'] if A in t['hashes']]
    qb['trackers'] = [t for t in qb['trackers'] if A in t['hashes']]
    deleted = []
    def factory(snapshot, label):
        class Fake:
            def __init__(self, _): self.current = copy.deepcopy(snapshot['torrents'])
            def overview(self): return copy.deepcopy(snapshot)
            def infos(self): return copy.deepcopy(self.current)
            def files(self, ident): return snapshot['files'][ident]
            def trackers(self, ident): return []
            def delete_tasks(self, ids):
                deleted.append((label, ids));self.current = [t for t in self.current if t['hash'] not in ids]
            def close(self): pass
        return Fake
    fleet = DownloaderFleet(Connection(qb_enabled=True, transmission_enabled=True), factory(qb, 'qb'), factory(tr, 'tr'))
    return fleet, qb, tr_id, deleted


def test_identical_hashes_are_distinct_tasks_and_shared_files_stay_protected():
    fleet, qb, tr_id, deleted = fleet_fixture()
    snapshot = fleet.overview()
    h = tr_id[3:]
    assert {t['hash'] for t in snapshot['torrents']} == {h, tr_id}
    snapshot['files'] = fleet.read_files(snapshot['torrents'], lambda *a: None)
    snapshot.update(files_complete=True, disk=qb['disk'])
    view = analyze(snapshot, Policy(include_cross_seed=True))
    assert len(view['cross_seed']['resources']) == 1
    plan = make_plan(snapshot, Policy(include_cross_seed=True), Selection(hashes=[h], delete_task_files=True, allow_protected=True))
    assert not plan['files'] and plan['protected_files']
    fleet.delete_tasks([tr_id])
    assert deleted == [('tr', [tr_id])] and {t['hash'] for t in fleet.infos()} == {h}
    assert fleet.confirmed_removed == {tr_id}


def test_torrent_backup_references_include_both_downloaders():
    fleet, qb, tr_id, _ = fleet_fixture()
    snapshot = fleet.overview()
    snapshot['files'] = fleet.read_files(snapshot['torrents'], lambda *a: None)
    backup = {**qb['disk']['files'][0], 'path': '/data/backup.torrent', 'torrent_hash_v1': tr_id[3:]}
    snapshot.update(files_complete=True, disk={**qb['disk'], 'files': [backup]})
    assert set(analyze(snapshot, Policy())['disk_files'][0]['refs']) == {tr_id[3:], tr_id}


def test_any_client_failure_aborts_combined_read_and_invalid_ids_do_not_mutate():
    fleet, _, tr_id, deleted = fleet_fixture()
    with pytest.raises(ValueError): fleet.delete_tasks([tr_id, 'all'])
    assert deleted == []
    def offline(): raise RuntimeError('offline')
    fleet.clients['transmission'].overview = offline
    with pytest.raises(RuntimeError, match='offline'): fleet.overview()


def test_partial_removal_is_recorded_and_stops_before_file_deletion():
    fleet, _, tr_id, deleted = fleet_fixture()
    def offline(ids): raise RuntimeError('offline')
    fleet.clients['transmission'].delete_tasks = offline
    with pytest.raises(RuntimeError): fleet.delete_tasks([tr_id[3:], tr_id])
    assert fleet.confirmed_removed == {tr_id[3:]}
    assert deleted == [('qb', [tr_id[3:]])]


def test_retained_transmission_task_blocks_file_delete_during_execution(tmp_path, monkeypatch):
    import importlib
    from qbclean.models import Connection
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path))
    from qbclean import server
    importlib.reload(server)
    fleet, qb, tr_id, deleted = fleet_fixture()
    snapshot = fleet.overview()
    snapshot.update(files=fleet.read_files(snapshot['torrents'], lambda *a: None), files_complete=True, disk=qb['disk'])
    server.state.snapshot = snapshot
    server.state.connection = Connection(qb_enabled=True, transmission_enabled=True)
    server.state.policy = Policy(include_cross_seed=True)
    plan = make_plan(snapshot, server.state.policy, Selection(hashes=[tr_id[3:]], delete_task_files=True, allow_protected=True))
    plan.update(id='cross-client-test', task_fingerprint=task_fingerprint(snapshot['torrents']), reference_digest=server.refs_digest(snapshot, server.state.policy))
    monkeypatch.setattr(server, 'downloader_client', lambda: fleet)
    def forbidden(*_): pytest.fail('shared file cleanup must not contact SSH when no files are deletable')
    monkeypatch.setattr(server, 'NASClient', forbidden)
    server.execute_plan(plan, lambda *a: None, confirm_protected=True)
    assert deleted == [('qb', [tr_id[3:]])]
    assert server.state.report['deleted_files'] == []
    assert {t['hash'] for t in server.state.snapshot['torrents']} == {tr_id}


def test_runtime_files_and_config_directory_are_excluded(tmp_path, native_worker):
    from qbclean.server import scan_excludes
    directory = tmp_path/'transmission-config';directory.mkdir()
    resume = tmp_path/'task.resume';resume.write_text('daemon state')
    config = directory/'settings.json';config.write_text('daemon config')
    old = tmp_path/'old.torrent';old.write_bytes(b'd4:infod4:name1:xee')
    exclusions = scan_excludes({'protected_paths':[str(directory)]}, Policy())
    result = native_worker.scan([str(tmp_path)],exclusions)
    assert [f['path'] for f in result['files']] == [native_worker.validate(str(old))]
    for path in [resume,config]:
        with pytest.raises(ValueError):
            native_worker.checked_file({'path': native_worker.validate(str(path))}, [str(tmp_path)], exclusions, remove=True)
        assert path.exists()
