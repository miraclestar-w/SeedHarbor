"""Scoped cleanup outside occupancy directories; temporary files and fake clients only."""
import copy
import importlib

import pytest

from qbclean.engine import analyze, make_plan
from qbclean.models import Policy, Selection
from qbclean.remote import dispatch, inspect_files, record, resolve_references, scan
from test_engine import A, B, fixture_snapshot


@pytest.fixture
def unmeasured(tmp_path):
    root = (tmp_path / 'music').resolve()
    album = root / 'album'
    album.mkdir(parents=True)
    song = album / 'song.flac'
    song.write_bytes(b'music')
    snapshot = fixture_snapshot()
    snapshot['disk'] = None
    for task in snapshot['torrents']:
        task.update(save_path=str(root), content_path=str(album))
    snapshot['torrents'][1].update(client_id='transmission')
    snapshot['files'] = {h: [{'name': 'album/song.flac', 'size': 5}] for h in (A, B)}
    policy = Policy(scan_roots=[], exclude_paths=[str(root)], include_cross_seed=True)
    return root, album, song, snapshot, policy


def preview(snapshot, policy, **kwargs):
    return make_plan(snapshot, policy, Selection(delete_task_files=True, allow_unmeasured=True, **kwargs),
                     reference_resolver=resolve_references, file_inspector=inspect_files)


def test_task_first_preview_deduplicates_cross_downloader_files_without_directory_walk(unmeasured, monkeypatch):
    root, album, song, snapshot, policy = unmeasured
    before = copy.deepcopy(snapshot)
    from qbclean import remote
    monkeypatch.setattr(remote.os, 'walk', lambda *a, **k: pytest.fail('must not walk directories'))
    groups = analyze(snapshot, policy)['cross_seed']['resources']
    plan = preview(snapshot, policy, resource_ids=[groups[0]['id']])
    assert plan['hashes'] == [A, B]
    assert [f['path'] for f in plan['files']] == [str(song)]
    assert plan['unmeasured_files'] == [str(song)]
    assert [d['path'] for d in plan['directories']] == [str(album)]
    assert plan['stats']['estimated_reclaim'] == song.stat().st_blocks * 512
    assert snapshot == before and policy.scan_roots == [] and policy.exclude_paths == [str(root)]
    assert root.exists() and song.exists()


def test_retained_transmission_task_keeps_shared_file_even_after_scope_confirmation(unmeasured):
    _, _, song, snapshot, policy = unmeasured
    plan = preview(snapshot, policy, hashes=[A])
    assert plan['files'] == [] and plan['unmeasured_files'] == []
    assert plan['protected_files'] == [{'path': str(song), 'retained_by': [B]}]
    assert plan['directories'] == []


def test_unmeasured_files_are_not_silently_omitted_from_a_file_cleanup(unmeasured):
    _, _, _, snapshot, policy = unmeasured
    with pytest.raises(ValueError, match='目录未统计'):
        make_plan(snapshot, policy, Selection(hashes=[A, B], delete_task_files=True))
    assert make_plan(snapshot, policy, Selection(hashes=[A, B]))['files'] == []


def test_incomplete_or_denied_inspection_blocks_preview(unmeasured):
    _, _, song, snapshot, policy = unmeasured
    for response in ({'results': []}, {'results': [{'path': str(song), 'status': 'error', 'reason': 'PermissionError'}]}):
        with pytest.raises(ValueError, match='尚未生成删除清单'):
            make_plan(snapshot, policy, Selection(hashes=[A, B], delete_task_files=True, allow_unmeasured=True),
                      file_inspector=lambda *args: response)


def test_missing_unmeasured_files_are_reported_without_faking_zero_existing_files(unmeasured):
    _, _, song, snapshot, policy = unmeasured
    song.unlink()
    plan = preview(snapshot, policy, hashes=[A, B])
    assert plan['files'] == [] and str(song) in plan['checked_missing']


def test_selected_symlink_or_system_protected_directory_cannot_be_overridden(unmeasured):
    root, _, song, snapshot, policy = unmeasured
    snapshot['protected_paths'] = [str(root)]
    with pytest.raises(ValueError, match='系统保护'):
        preview(snapshot, policy, hashes=[A, B])
    snapshot.pop('protected_paths')
    target = root / 'real.flac'
    song.rename(target)
    song.symlink_to(target)
    with pytest.raises(ValueError, match='普通文件'):
        preview(snapshot, policy, hashes=[A, B])
    assert target.exists()


def test_scope_exception_applies_only_to_exact_files_and_never_to_system_backups(unmeasured):
    root, _, song, snapshot, policy = unmeasured
    plan = preview(snapshot, policy, hashes=[A, B])
    other = root / 'keep.flac'
    other.write_bytes(b'keep')
    request = {'op': 'delete', 'roots': plan['roots'], 'excludes': policy.exclude_paths,
               'approved_paths': plan['unmeasured_files'], 'files': [record(str(other), other.stat())]}
    assert not dispatch(request)['results'][0]['ok']
    assert other.exists()
    backup = root / 'BT_backup'
    backup.mkdir()
    torrent = backup / 'live.torrent'
    torrent.write_bytes(b'live')
    request.update(approved_paths=[str(torrent)], files=[record(str(torrent), torrent.stat())])
    assert not dispatch(request)['results'][0]['ok'] and torrent.exists()
    request.update(approved_paths=[str(song)], files=plan['files'], hard_excludes=[str(root)])
    assert not dispatch(request)['results'][0]['ok'] and song.exists()


def test_partial_scan_errors_only_require_selected_metadata_and_keep_alias_targets(unmeasured):
    root, album, song, snapshot, policy = unmeasured
    snapshot['disk'] = {'files': [], 'roots': [str(root)], 'errors': [{'path': str(album), 'reason': 'old error'}]}
    # Retained alias inside the failed directory must still protect the actual file.
    alias = album / 'alias.flac'
    alias.symlink_to(song)
    snapshot['files'][B] = [{'name': 'album/alias.flac', 'size': 5}]
    plan = preview(snapshot, policy, hashes=[A])
    assert plan['files'] == []
    assert plan['protected_files'] == [{'path': str(song), 'retained_by': [B]}]


@pytest.mark.parametrize('changed,extra_file', [(False, False), (False, True), (True, False)])
def test_scoped_execution_requires_confirmation_rechecks_identity_and_cleans_only_empty_parents(unmeasured, tmp_path, monkeypatch, changed, extra_file):
    root, album, song, snapshot, policy = unmeasured
    if extra_file:
        (album / 'cover.jpg').write_bytes(b'not a downloader reference')
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'local'))
    from qbclean import server
    importlib.reload(server)
    server.state.snapshot, server.state.policy = snapshot, policy
    removed, ops = [], []
    class Downloads:
        def __init__(self, *_): self.current = copy.deepcopy(snapshot['torrents'])
        def overview(self): return copy.deepcopy(snapshot)
        def infos(self): return copy.deepcopy(self.current)
        def read_files(self, *_): return copy.deepcopy(snapshot['files'])
        def delete_tasks(self, hashes):
            removed.extend(hashes)
            self.current = [t for t in self.current if t['hash'] not in hashes]
        def close(self): pass
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, request):
            ops.append(request['op'])
            assert request['op'] != 'scan'
            return dispatch(request)
    monkeypatch.setattr(server, 'downloader_client', Downloads)
    monkeypatch.setattr(server, 'NASClient', NAS)
    plan = server.plan(Selection(hashes=[A, B], delete_task_files=True, allow_unmeasured=True))
    with pytest.raises(ValueError, match='二次确认'):
        server.execute_plan(plan, lambda *a: None)
    assert not removed and song.exists()
    if changed:
        song.write_bytes(b'file changed after review')
        with pytest.raises(ValueError, match='文件'):
            server.execute_plan(plan, lambda *a: None, confirm_unmeasured=True)
        assert removed == [] and song.exists()
    else:
        server.execute_plan(plan, lambda *a: None, confirm_unmeasured=True)
        assert removed == [A, B] and not song.exists() and root.exists()
        assert album.exists() == extra_file
        if extra_file:
            assert (album / 'cover.jpg').exists()
        assert server.state.report['unmeasured_files'] == [str(song)]
    assert policy.exclude_paths == [str(root)] and policy.scan_roots == []
