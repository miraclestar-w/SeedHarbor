"""Real filesystem fixtures, with fake qB/SSH: never touch a live NAS."""
import copy
import importlib

import pytest

from qbclean.engine import make_plan
from qbclean.models import Policy, Selection
from qbclean.remote import dispatch, resolve_references, scan
from test_engine import A, B, fixture_snapshot


@pytest.fixture
def scope(tmp_path):
    root = (tmp_path / 'nas').resolve()
    excluded = root / 'excluded'
    excluded.mkdir(parents=True)
    (root / 'chosen.mkv').write_bytes(b'chosen')
    (excluded / 'kept.mkv').write_bytes(b'kept')
    s = fixture_snapshot(False)
    for t in s['torrents']:
        name = 'chosen.mkv' if t['hash'] == A else 'excluded/kept.mkv'
        t.update(save_path=str(root), content_path=str(root / name))
        s['files'][t['hash']] = [{'name': name, 'size': (root / name).stat().st_size}]
    policy = Policy(exclude_paths=[str(excluded)])
    s['disk'] = scan([str(root)], policy.exclude_paths)
    return root, excluded, s, policy


def preview(s, policy, **selection):
    return make_plan(s, policy, Selection(**selection), reference_resolver=resolve_references)


def test_ordinary_excluded_retained_files_do_not_block_other_directories(scope):
    root, excluded, s, policy = scope
    before = copy.deepcopy(s)
    p = preview(s, policy, hashes=[A], delete_task_files=True)
    assert [f['path'] for f in p['files']] == [str(root / 'chosen.mkv')]
    assert p['protected_files'] == []
    assert len(p['reference_paths']) == 3  # real, incomplete, .unwanted variants
    assert s == before and policy.exclude_paths == [str(excluded)]


@pytest.mark.parametrize('directory_link', [False, True])
def test_alias_hidden_inside_exclusion_protects_actual_target(scope, directory_link):
    root, excluded, s, policy = scope
    kept = excluded / 'kept.mkv'
    kept.unlink()
    if directory_link:
        excluded.rmdir()
        excluded.symlink_to(root, target_is_directory=True)
        s['files'][B][0]['name'] = 'excluded/chosen.mkv'
    else:
        kept.symlink_to('../chosen.mkv')
    p = preview(s, policy, hashes=[A], delete_task_files=True)
    assert p['files'] == []
    assert p['protected_files'] == [{'path': str(root / 'chosen.mkv'), 'retained_by': [B]}]
    assert p['stats']['estimated_reclaim'] == 0


def test_orphan_found_to_be_symlink_target_is_kept(scope):
    root, excluded, s, policy = scope
    (root / 'orphan.mkv').write_bytes(b'orphan')
    kept = excluded / 'kept.mkv'
    kept.unlink()
    kept.symlink_to(root / 'orphan.mkv')
    s['disk'] = scan([str(root)], policy.exclude_paths)
    p = preview(s, policy, orphan_paths=[str(root / 'orphan.mkv')])
    assert p['files'] == [] and p['hashes'] == []
    assert p['protected_files'] == [{'path': str(root / 'orphan.mkv'), 'retained_by': [B]}]


def test_scanned_file_symlink_also_protects_target(scope):
    root, excluded, s, _ = scope
    kept = excluded / 'kept.mkv'
    kept.unlink()
    kept.symlink_to(root / 'chosen.mkv')
    s['disk'] = scan([str(root)], [])
    p = preview(s, Policy(), hashes=[A], delete_task_files=True)
    assert p['files'] == [] and len(p['protected_files']) == 1


def test_resolved_reference_keeps_parent_directory(scope):
    root, excluded, s, policy = scope
    folder = root / 'release'
    folder.mkdir()
    (root / 'chosen.mkv').rename(folder / 'chosen.mkv')
    (folder / 'other.mkv').write_bytes(b'other')
    s['files'][A] = [{'name': 'release/chosen.mkv'}, {'name': 'release/other.mkv'}]
    kept = excluded / 'kept.mkv'
    kept.unlink()
    kept.symlink_to(folder / 'other.mkv')
    s['disk'] = scan([str(root)], policy.exclude_paths)
    p = preview(s, policy, hashes=[A], delete_task_files=True)
    assert [f['path'] for f in p['files']] == [str(folder / 'chosen.mkv')]
    assert p['directories'] == []


def test_missing_file_and_dangling_link_are_distinct_from_permission_errors(scope, monkeypatch):
    root, excluded, s, policy = scope
    kept = excluded / 'kept.mkv'
    kept.unlink()
    kept.symlink_to(excluded / 'absent.mkv')
    assert resolve_references([str(kept)])[0]['status'] == 'missing'
    assert preview(s, policy, hashes=[A], delete_task_files=True)['files']
    from qbclean import remote
    original = remote.os.path.realpath
    def denied(path, **kwargs):
        if path == str(kept):
            raise PermissionError('test-only')
        return original(path, **kwargs)
    monkeypatch.setattr(remote.os.path, 'realpath', denied)
    with pytest.raises(ValueError, match='PermissionError') as exc:
        preview(s, policy, hashes=[A], delete_task_files=True)
    assert str(kept) in str(exc.value)


def test_loop_and_nonfile_targets_are_unknown(scope):
    _, excluded, _, _ = scope
    loop = excluded / 'loop'
    loop.symlink_to(loop)
    rows = resolve_references([str(loop), str(excluded)])
    assert all(r['status'] == 'error' for r in rows)


def test_incomplete_metadata_response_fails_closed(scope):
    _, excluded, s, policy = scope
    with pytest.raises(ValueError, match='未返回有效核对结果') as exc:
        make_plan(s, policy, Selection(hashes=[A], delete_task_files=True), reference_resolver=lambda _: [])
    assert str(excluded) in str(exc.value)


def test_task_only_and_already_protected_files_need_no_metadata_request(scope):
    _, _, s, policy = scope
    def unexpected(_):
        pytest.fail('no file deletion means no reference metadata request')
    p = make_plan(s, policy, Selection(hashes=[A]), reference_resolver=unexpected)
    assert not p['files'] and not p['reference_paths']
    s['files'][B].append(s['files'][A][0])
    policy.include_cross_seed = True
    p = make_plan(s, policy, Selection(hashes=[A], delete_task_files=True), reference_resolver=unexpected)
    assert not p['files'] and len(p['protected_files']) == 1


def test_delete_batch_rechecks_aliases_before_unlink(scope):
    root, excluded, s, policy = scope
    p = preview(s, policy, hashes=[A], delete_task_files=True)
    kept = excluded / 'kept.mkv'
    kept.unlink()
    kept.symlink_to(root / 'chosen.mkv')
    with pytest.raises(ValueError, match='仍被保留任务引用'):
        dispatch({'op': 'delete', 'files': p['files'], 'roots': p['roots'],
                  'excludes': policy.exclude_paths, 'retained_paths': p['reference_paths']})
    assert (root / 'chosen.mkv').is_file() and kept.is_file()


@pytest.mark.parametrize('changed_at', ['never', 'before_execute', 'after_tasks_removed'])
def test_execution_rechecks_excluded_references(scope, tmp_path, monkeypatch, changed_at):
    root, excluded, s, policy = scope
    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path / 'local'))
    from qbclean import server
    importlib.reload(server)
    server.state.snapshot, server.state.policy = s, policy
    removed, ops = [], []
    def change_alias():
        kept = excluded / 'kept.mkv'
        kept.unlink()
        kept.symlink_to(root / 'chosen.mkv')
    class QB:
        def __init__(self, *_): self.current = copy.deepcopy(s['torrents'])
        def overview(self): return copy.deepcopy(s)
        def infos(self): return self.current
        def read_files(self, *_): return copy.deepcopy(s['files'])
        def delete_tasks(self, hashes):
            removed.extend(hashes)
            self.current = [t for t in self.current if t['hash'] not in hashes]
            if changed_at == 'after_tasks_removed': change_alias()
        def close(self): pass
    class NAS:
        def __init__(self, *_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def run(self, req):
            ops.append(req['op'])
            return dispatch(req)
    monkeypatch.setattr(server, 'QBClient', QB)
    monkeypatch.setattr(server, 'NASClient', NAS)
    p = server.plan(Selection(hashes=[A], delete_task_files=True))
    assert ops == ['resolve_refs']
    if changed_at == 'before_execute': change_alias()
    if changed_at == 'never':
        server.execute_plan(p, lambda *args: None)
        assert not (root / 'chosen.mkv').exists()
        assert removed == [A] and ops == ['resolve_refs', 'resolve_refs', 'check', 'delete']
    else:
        with pytest.raises(ValueError, match='变化|仍被保留任务引用'):
            server.execute_plan(p, lambda *args: None)
        assert (root / 'chosen.mkv').is_file()
        assert removed == ([] if changed_at == 'before_execute' else [A])
        assert server.state.report['deleted_files'] == []
    assert (excluded / 'kept.mkv').is_file()


def test_reference_parent_metadata_is_reused_only_within_one_check(tmp_path, monkeypatch):
    from qbclean import remote
    first, second = tmp_path / 'a', tmp_path / 'b'
    first.write_bytes(b'a'); second.write_bytes(b'b')
    realpath, calls = remote.os.path.realpath, []
    def observed(path, **kwargs):
        calls.append(path)
        return realpath(path, **kwargs)
    monkeypatch.setattr(remote.os.path, 'realpath', observed)
    paths = [str(first), str(second)]
    assert all(r['status'] == 'file' for r in resolve_references(paths))
    assert calls.count(str(tmp_path)) == 1
    second.unlink(); second.symlink_to(first)
    results = resolve_references(paths)
    assert results[1]['target'] == str(first)
    assert calls.count(str(tmp_path)) == 2
