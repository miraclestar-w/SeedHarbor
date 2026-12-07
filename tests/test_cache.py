import copy
import os
import time

import pytest

from qbclean.cache import FILE_TTL, TRACKER_TTL, after_cleanup, merge_disk, merge_snapshot
from qbclean.engine import make_plan
from qbclean.models import Policy, Selection
from qbclean.qbit import QBClient
from qbclean.remote import stat_signature
from test_engine import A, B, fixture_snapshot


def cached():
    snapshot = fixture_snapshot()
    snapshot['details'] = {A: [], B: []}
    snapshot['file_checked_at'] = {A: time.time(), B: time.time()}
    snapshot['tracker_checked_at'] = dict(snapshot['file_checked_at'])
    return snapshot


class FakeQB(QBClient):
    def __init__(self):
        self.calls = []
        self.fail = None
    def files(self, h):
        self.calls.append(('files', h))
        if self.fail == h:
            raise RuntimeError('temporary failure')
        return [{'name': h + '.mkv', 'size': 100}]
    def trackers(self, h):
        self.calls.append(('trackers', h))
        return []


def update(previous, fresh=None, force=False):
    fresh = merge_snapshot(copy.deepcopy(fresh or previous), previous)
    qb = FakeQB()
    qb.details(fresh, lambda *a: None, force=force)
    return fresh, qb


def test_unchanged_completed_tasks_make_no_detail_requests_and_keep_disk_age():
    old = cached()
    old['disk']['scanned_at'] = 123
    fresh, qb = update(old)
    assert qb.calls == []
    assert fresh['files'] == old['files']
    assert fresh['disk'] is old['disk']
    assert fresh['file_checked_at'] == old['file_checked_at']
    assert fresh['sync_stats']['files_reused'] == 2


def test_only_new_or_moved_task_is_fetched_and_removed_entries_are_pruned():
    old = cached()
    fresh = copy.deepcopy(old)
    fresh['torrents'][0]['save_path'] = '/moved'
    fresh['torrents'][1]['hash'] = 'c' * 40
    result, qb = update(old, fresh)
    assert set(qb.calls) == {('files', A), ('trackers', A), ('files', 'c' * 40), ('trackers', 'c' * 40)}
    assert B not in result['files']
    assert result['sync_stats']['added'] == result['sync_stats']['removed'] == 1


def test_counter_or_label_updates_keep_file_list_but_tracker_changes_refresh_status():
    old = cached()
    fresh = copy.deepcopy(old)
    fresh['torrents'][0].update(uploaded=99999, tags='用途', category='电影')
    fresh['trackers'][0]['id'] = 'new tracker URL fingerprint'
    result, qb = update(old, fresh)
    assert qb.calls == [('trackers', A)]
    assert result['files'] == old['files']


@pytest.mark.parametrize('field,value', [('progress', .5), ('state', 'moving'), ('name', 'renamed'), ('added_on', 1)])
def test_unstable_or_renamed_or_readded_tasks_are_not_reused(field, value):
    old = cached()
    fresh = copy.deepcopy(old)
    fresh['torrents'][0][field] = value
    result, qb = update(old, fresh)
    assert set(qb.calls) == {('files', A), ('trackers', A)}
    assert result['sync_stats']['files_reused'] == 1


def test_expiry_refreshes_only_expired_data_and_force_reads_all():
    old = cached()
    old['file_checked_at'][A] -= FILE_TTL + 1
    old['tracker_checked_at'][B] -= TRACKER_TTL + 1
    _, qb = update(old)
    assert set(qb.calls) == {('files', A), ('trackers', B)}
    _, qb = update(old, force=True)
    assert len(qb.calls) == 4


def test_partial_failure_keeps_successes_and_retries_only_failed_file_list():
    old = cached()
    snapshot = merge_snapshot(copy.deepcopy(old), old)
    qb = FakeQB()
    qb.fail = A
    qb.details(snapshot, lambda *a: None, force=True)
    assert not snapshot['files_complete'] and B in snapshot['files'] and A in snapshot['details']
    retry, qb = update(snapshot)
    assert qb.calls == [('files', A)]
    assert retry['files_complete'] and not retry['detail_errors']


def test_cleanup_preserves_known_results_but_requires_comparison_before_new_plan():
    old = cached()
    result = after_cleanup(old, {'removed_tasks': [A], 'deleted_files': ['/data/orphan.bin']})
    assert len(old['torrents']) == 2
    assert [t['hash'] for t in result['torrents']] == [B]
    assert set(result['files']) == {B}
    assert [f['path'] for f in result['disk']['files']] == ['/data/movie.mkv']
    with pytest.raises(ValueError, match='同步'):
        make_plan(result, Policy(include_cross_seed=True), Selection(hashes=[B]))
    refreshed, qb = update(result)
    assert not refreshed['needs_refresh'] and qb.calls == []


def test_disk_delta_detects_content_changes_even_when_directory_mtime_is_unchanged(tmp_path, native_worker):
    scan = native_worker.scan
    norm = lambda p: native_worker.validate(str(p))
    a, b = tmp_path/'a.mkv', tmp_path/'b.mkv'
    a.write_bytes(b'old');b.write_bytes(b'unchanged')
    before = scan([str(tmp_path)], [])
    dir_mtime = tmp_path.stat().st_mtime_ns
    a.write_bytes(b'longer new content')
    # Some Windows filesystems also update the directory timestamp on writes.
    # Restore it so this checks file metadata rather than directory freshness.
    os.utime(tmp_path, ns=(tmp_path.stat().st_atime_ns, dir_mtime))
    assert tmp_path.stat().st_mtime_ns == dir_mtime
    delta = scan([str(tmp_path)], [], {f['path']: stat_signature(f) for f in before['files']})
    assert [f['path'] for f in delta['files']] == [norm(a)]
    assert delta['sync_stats']['reused'] == 1
    merged = merge_disk(before, delta)
    assert len(merged['files']) == 2
    assert next(f['size'] for f in merged['files'] if f['path'] == norm(a)) == len(b'longer new content')


def test_disk_delta_add_remove_exclude_and_skip_unchanged_torrent_parsing(tmp_path, monkeypatch, native_worker):
    scan = native_worker.scan
    norm = lambda p: native_worker.validate(str(p))
    torrent, removed = tmp_path/'a.torrent', tmp_path/'remove.txt'
    torrent.write_bytes(b'd4:infod4:name1:xee');removed.write_bytes(b'old')
    before = scan([str(tmp_path)], [])
    removed.unlink();(tmp_path/'new.mkv').write_bytes(b'new')
    monkeypatch.setattr(native_worker, 'torrent_hashes', lambda p: pytest.fail('unchanged torrent must not be read again'))
    known = {f['path']: stat_signature(f) for f in before['files']}
    delta = scan([str(tmp_path)], [], known)
    assert delta['removed'] == [norm(removed)] and delta['sync_stats']['reused'] == 1
    merged = merge_disk(before, delta)
    assert next(f for f in merged['files'] if f['path'] == norm(torrent))['torrent_hash_v1']
    delta = scan([str(tmp_path)], [str(torrent)], known)
    assert norm(torrent) in delta['removed']


def test_disk_error_preserves_previous_rows_and_blocks_file_cleanup(tmp_path, monkeypatch, native_worker):
    scan = native_worker.scan
    path = tmp_path/'movie.mkv';path.write_bytes(b'content')
    before = scan([str(tmp_path)], [])
    # Windows validates pinned handles; POSIX validates lstat metadata.
    owner, method = (native_worker, 'held') if os.name == 'nt' else (native_worker.os, 'lstat')
    original = getattr(owner, method)
    def denied(p, *a, **k):
        if native_worker.validate(str(p)) == native_worker.validate(str(path)):
            raise PermissionError('denied')
        return original(p, *a, **k)
    monkeypatch.setattr(owner, method, denied)
    delta = scan([str(tmp_path)], [], {f['path']: stat_signature(f) for f in before['files']})
    assert delta['errors'] and not delta['removed']
    assert merge_disk(before, delta)['files'] == before['files']


def test_cached_paths_still_count_toward_scan_limit(tmp_path, monkeypatch, native_worker):
    scan = native_worker.scan
    for i in range(3):
        (tmp_path/str(i)).write_bytes(b'content')
    before = scan([str(tmp_path)], [])
    monkeypatch.setattr(native_worker, 'MAX_FILES', 1)
    delta = scan([str(tmp_path)], [], {f['path']: stat_signature(f) for f in before['files']})
    assert delta['errors'] and delta['sync_stats']['checked'] == 1
    assert len(merge_disk(before, delta)['files']) == 3


def test_incremental_directory_inventory_merges_changes_and_removals(tmp_path, native_worker):
    scan = native_worker.scan
    norm = lambda p: native_worker.validate(str(p))
    (tmp_path/'old').mkdir()
    initial=scan([str(tmp_path)],[])
    (tmp_path/'old').rmdir();(tmp_path/'new').mkdir()
    delta=scan([str(tmp_path)],[],{}, {d['path']:stat_signature(d) for d in initial['directories']})
    merged=merge_disk(initial,delta)
    assert {d['path'] for d in merged['directories']}=={norm(tmp_path),norm(tmp_path/'new')}
    assert norm(tmp_path/'old') in delta['removed_directories']
