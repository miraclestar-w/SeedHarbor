"""Acceptance flows through the HTTP API, using only a disposable local lab."""
import copy
import os
import time

import pytest

from cleanup_lab import CleanupLab, A, B, C, D
from test_server import context

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='Temporary POSIX file worker; native Windows validation is separate')


@pytest.fixture
def lab(context, tmp_path, monkeypatch):
    server, client, headers = context
    rig = CleanupLab(tmp_path / 'nas')
    monkeypatch.setattr(server, 'QBClient', rig.factory('qb'))
    monkeypatch.setattr(server, 'TransmissionClient', rig.factory('transmission'))
    monkeypatch.setattr(server, 'NASClient', rig.nas_factory())
    yield server, client, headers, rig
    rig.release.set()
    wait_job(client, headers)


def get(client, headers, path):
    response = client.get('/api/' + path, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def post(client, headers, path, body=None):
    response = client.post('/api/' + path, headers=headers, json=body or {})
    assert response.status_code == 200, response.text
    return response.json()


def wait_job(client, headers):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        job = get(client, headers, 'job')
        if not job or job['status'] != 'running': return job
        time.sleep(.01)
    pytest.fail('acceptance job did not finish')


def run(client, headers, path, body=None, status='done'):
    post(client, headers, path, body)
    job = wait_job(client, headers)
    assert job['status'] == status, job
    return job


def prepare(lab, *, protected=False):
    server, client, headers, rig = lab
    post(client, headers, 'connection', rig.connection)
    policy = rig.policy
    if protected: policy['sites'] = {'retire.pt': {'mode': 'keep'}}
    post(client, headers, 'policy', policy)
    run(client, headers, 'refresh')
    run(client, headers, 'details')
    run(client, headers, 'disk')
    return get(client, headers, 'data')


def preview(lab, selection):
    _, client, headers, rig = lab
    before = copy.deepcopy(rig.writes)
    job = run(client, headers, 'preview', selection)
    assert rig.writes == before, 'preview must never mutate tasks or files'
    return get(client, headers, 'plan/' + job['result_id'])


def execute(lab, plan, **extra):
    _, client, headers, _ = lab
    return run(client, headers, 'execute', {'plan_id': plan['id'], 'confirmation': '确认清理', **extra})


def test_first_use_to_protected_group_cleanup_verification_and_archived_totals(lab):
    server, client, headers, rig = lab
    bootstrap = get(client, headers, 'bootstrap')
    assert not bootstrap['has_snapshot'] and not bootstrap['connection']['qb_url']
    assert get(client, headers, 'data') is None
    view = prepare(lab, protected=True)
    assert view['files_complete'] and view['disk_scanned']
    assert view['roots'] == [str(rig.root)]
    groups = view['cross_seed']['resources']
    assert {frozenset(g['hashes']) for g in groups} == {frozenset((A, B)), frozenset((C, D))}
    selected = next(g for g in groups if C in g['hashes'])
    # The backend enforces the same keep-site exclusion used by the grid.
    blocked = run(client, headers, 'preview', {'resource_ids': [selected['id']],
                  'keep_sites': ['retire.pt'], 'allow_protected': True}, status='error')
    assert '保留' in blocked['message'] and not rig.writes
    plan = preview(lab, {'resource_ids': [selected['id']], 'keep_sites': ['keep.pt'],
                        'delete_task_files': True, 'allow_protected': True})
    assert set(plan['hashes']) == {C, D} and len(plan['files']) == 1
    assert [d['path'] for d in plan['directories']] == [str(rig.root / 'retire')]
    assert plan['overridden_tasks']
    for body in ({'confirmation': 'yes'}, {'confirmation': '确认清理'}):
        response = client.post('/api/execute', headers=headers, json={'plan_id': plan['id'], **body})
        assert response.status_code == 400
    assert not rig.writes
    scans = rig.calls.count('scan')
    execute(lab, plan, confirm_protected=True)
    result = get(client, headers, 'history/' + plan['id'])
    assert result['summary']['status'] == 'done'
    assert result['summary']['removed_tasks'] == 2 and result['summary']['deleted_files'] == 1
    assert result['summary']['removed_directories'] == 1
    assert result['verification']['status'] == 'verified'
    assert result['space']['status'] == 'measured'
    assert len(result['space']['volumes']) == 1
    assert result['space']['net_change'] is not None
    assert result['auto_sync']['status'] == 'done'
    assert not (rig.root / 'retire').exists()
    assert (rig.root / 'series/shared.mkv').exists() and (rig.root / 'unused.bin').exists()
    after = get(client, headers, 'data')
    assert {t['hash'] for t in after['tasks']} == {A, B}
    assert not after['cache']['needs_refresh'] and rig.calls.count('scan') == scans
    writes = copy.deepcopy(rig.writes)
    run(client, headers, 'history/' + plan['id'] + '/verify')
    assert rig.writes == writes
    totals = get(client, headers, 'history/stats')
    assert totals['removed_tasks'] == 2 and totals['estimated_reclaim'] == plan['stats']['estimated_reclaim']
    assert client.delete('/api/history/' + plan['id'], headers=headers).status_code == 200
    assert not get(client, headers, 'history')
    assert get(client, headers, 'history/stats') == totals
    server.state = server.State()
    headers['X-Local-Token'] = get(client, headers, 'bootstrap')['token']
    assert get(client, headers, 'history/stats') == totals
    assert server.state.policy.sites['retire.pt'].mode == 'keep'
    assert {t['hash'] for t in get(client, headers, 'data')['tasks']} == {A, B}


def test_partial_overlap_keeps_other_downloader_files(lab):
    _, client, headers, rig = lab
    prepare(lab)
    plan = preview(lab, {'hashes': [A], 'delete_task_files': True})
    assert [f['path'] for f in plan['files']] == [str(rig.root / 'series/qb-only.mkv')]
    assert plan['protected_files'][0]['retained_by'] == [B]
    execute(lab, plan)
    assert B in rig.tasks and not (rig.root / 'series/qb-only.mkv').exists()
    assert (rig.root / 'series/shared.mkv').exists() and (rig.root / 'series/tr-only.mkv').exists()
    assert get(client, headers, 'history/' + plan['id'])['verification']['status'] == 'verified'


def test_task_only_and_orphan_cleanup_are_separate_reviewed_actions(lab):
    _, client, headers, rig = lab
    prepare(lab)
    plan = preview(lab, {'hashes': [C, D]})
    calls = len(rig.calls)
    execute(lab, plan)
    assert len(rig.calls) == calls, 'task-only removal must not contact NAS'
    assert (rig.root / 'retire/solo.mkv').exists()
    view = get(client, headers, 'data')
    assert next(f for f in view['disk_files'] if f['path'].endswith('/retire/solo.mkv'))['orphan']
    orphan = preview(lab, {'orphan_paths': [str(rig.root / 'retire/solo.mkv')]})
    assert not orphan['hashes'] and len(orphan['files']) == 1
    execute(lab, orphan)
    assert not (rig.root / 'retire').exists() and (rig.root / 'unused.bin').exists()


@pytest.mark.parametrize('fault', ['transmission', 'delete'])
def test_lost_response_restart_and_readonly_recovery_never_resend_deletion(lab, fault):
    server, client, headers, rig = lab
    prepare(lab)
    plan = preview(lab, {'hashes': [C, D], 'delete_task_files': True})
    rig.fault, rig.offline = fault, True
    run(client, headers, 'execute', {'plan_id': plan['id'], 'confirmation': '确认清理'}, status='error')
    result = get(client, headers, 'history/' + plan['id'])
    assert result['summary']['status'] == 'unknown'
    assert client.delete('/api/history/' + plan['id'], headers=headers).status_code == 400
    run(client, headers, 'preview', {'hashes': [A]}, status='error')
    writes = copy.deepcopy(rig.writes)
    server.state = server.State()
    headers['X-Local-Token'] = get(client, headers, 'bootstrap')['token']
    rig.offline = False
    run(client, headers, 'history/' + plan['id'] + '/reconcile')
    result = get(client, headers, 'history/' + plan['id'])
    assert not result['summary']['pending'] and not result['summary']['pending_metadata']
    assert result['summary']['removed_tasks'] == 2
    assert result['summary']['deleted_files'] == (1 if fault == 'delete' else 0)
    assert rig.writes == writes and not get(client, headers, 'data')['cache']['needs_refresh']
    assert client.post('/api/execute', headers=headers, json={'plan_id': plan['id'], 'confirmation': '确认清理'}).status_code == 400


def test_repeat_execute_and_configuration_changes_are_locked(lab):
    _, client, headers, rig = lab
    prepare(lab)
    plan = preview(lab, {'hashes': [C, D]})
    rig.release.clear()
    body = {'plan_id': plan['id'], 'confirmation': '确认清理'}
    post(client, headers, 'execute', body)
    try:
        assert rig.entered.wait(2)
        for path, request in [('execute', body), ('connection', rig.connection), ('policy', rig.policy)]:
            assert client.post('/api/' + path, headers=headers, json=request).status_code == 409
    finally:
        rig.release.set()
    assert wait_job(client, headers)['status'] == 'done'
    assert client.post('/api/execute', headers=headers, json=body).status_code == 400
    assert len(rig.writes) == 2 and (rig.root / 'retire/solo.mkv').exists()


def test_changed_file_stops_before_task_removal(lab):
    _, client, headers, rig = lab
    prepare(lab)
    plan = preview(lab, {'hashes': [C, D], 'delete_task_files': True})
    (rig.root / 'retire/solo.mkv').write_bytes(b'changed after review')
    run(client, headers, 'execute', {'plan_id': plan['id'], 'confirmation': '确认清理'}, status='error')
    assert not rig.writes and set(rig.tasks) == {A, B, C, D}
    result = get(client, headers, 'history/' + plan['id'])
    assert result['summary']['status'] == 'error' and result['summary']['removed_tasks'] == 0
    assert result['not_completed']['files'] == [str(rig.root / 'retire/solo.mkv')]


def test_hardlink_reclaim_is_counted_only_after_last_reviewed_link(lab):
    _, client, headers, rig = lab
    os.link(rig.root / 'retire/solo.mkv', rig.root / 'retained-link.mkv')
    prepare(lab)
    plan = preview(lab, {'hashes': [C, D], 'delete_task_files': True})
    assert plan['stats']['estimated_reclaim'] == 0
    execute(lab, plan)
    assert (rig.root / 'retained-link.mkv').exists()
    assert get(client, headers, 'history/stats')['estimated_reclaim'] == 0
    scans = rig.calls.count('scan')
    final_link = preview(lab, {'orphan_paths': [str(rig.root / 'retained-link.mkv')]})
    assert final_link['files'][0]['nlink'] == 1 and final_link['stats']['estimated_reclaim'] > 0
    execute(lab, final_link)
    assert rig.calls.count('scan') == scans
    assert get(client, headers, 'history/stats')['estimated_reclaim'] == final_link['stats']['estimated_reclaim']


def test_unmeasured_scope_needs_its_own_confirmation_and_never_expands_settings(lab):
    server, client, headers, rig = lab
    post(client, headers, 'connection', rig.connection)
    policy = {**rig.policy, 'scan_roots': [], 'exclude_paths': [str(rig.root)]}
    post(client, headers, 'policy', policy)
    run(client, headers, 'details')
    plan = preview(lab, {'hashes': [C, D], 'delete_task_files': True, 'allow_unmeasured': True})
    assert plan['unmeasured_files'] == [str(rig.root / 'retire/solo.mkv')]
    response = client.post('/api/execute', headers=headers, json={'plan_id': plan['id'], 'confirmation': '确认清理'})
    assert response.status_code == 400 and not rig.writes
    execute(lab, plan, confirm_unmeasured=True)
    assert not (rig.root / 'retire').exists() and 'scan' not in rig.calls
    assert server.state.policy.scan_roots == [] and server.state.policy.exclude_paths == [str(rig.root)]


def test_partial_file_batch_reports_completed_and_remaining_without_retry(lab):
    _, client, headers, rig = lab
    extra = rig.root / 'retire/extra.mkv'
    extra.write_bytes(b'additional file')
    rig.files[C].append({'name': 'retire/extra.mkv', 'size': extra.stat().st_size})
    prepare(lab)
    plan = preview(lab, {'hashes': [C, D], 'delete_task_files': True})
    assert len(plan['files']) == 2
    rig.fault = 'partial'
    run(client, headers, 'execute', {'plan_id': plan['id'], 'confirmation': '确认清理'}, status='error')
    result = get(client, headers, 'history/' + plan['id'])
    assert result['summary']['removed_tasks'] == 2 and result['summary']['deleted_files'] == 1
    assert len(result['not_completed']['files']) == 1
    assert (rig.root / 'retire').exists()
    assert len([op for op, _ in rig.writes if op == 'delete']) == 1
    assert not result['summary']['pending']
