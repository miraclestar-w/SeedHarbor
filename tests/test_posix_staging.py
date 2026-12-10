"""Adversarial interleavings and process loss on temporary POSIX files only."""
import ctypes
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from hypothesis import given, settings, strategies as st
import pytest

from qbclean import operations, remote

pytestmark = pytest.mark.skipif(os.name == 'nt', reason='POSIX staging; Windows uses pinned handles')


def approved(path):
    return remote.record(str(path), path.lstat())


def guard(path):
    return path.parent / remote.staging_name(path.name)


def delete(path, item=None):
    return remote.dispatch({'op': 'delete', 'roots': [str(path.parent)], 'files': [item or approved(path)]})


def report_for(path):
    report = {'removed_tasks': [], 'deleted_files': [], 'removed_directories': [], 'skipped': []}
    op = operations.begin(report, 'files', [str(path)], lambda: None)
    return report, op


@settings(max_examples=100)
@given(st.binary(min_size=1, max_size=1024), st.sampled_from(['file', 'link', 'directory', 'fifo']), st.booleans())
def test_substitution_after_pinning_is_preserved_or_restored(content, kind, conflict):
    with tempfile.TemporaryDirectory(prefix='seedharbor-stage-') as directory:
        root = Path(directory).resolve()
        path, replacement = root / 'target', root / 'replacement'
        path.write_bytes(b'approved')
        if kind == 'file':
            replacement.write_bytes(content)
        elif kind == 'link':
            (root / 'kept').write_bytes(content)
            replacement.symlink_to(root / 'kept')
        elif kind == 'directory':
            replacement.mkdir()
            (replacement / 'kept').write_bytes(content)
        else:
            os.mkfifo(replacement)
        replacement_id = replacement.lstat().st_ino
        rename = os.rename

        def substitute(src, dst, **kwargs):
            assert src == path.name and dst == 'entry'
            # os.replace cannot replace a file with a directory; external removal
            # is deliberate here, and is not the cleanup worker's operation.
            path.unlink()
            os.replace(replacement, path)
            rename(src, dst, **kwargs)
            if conflict:
                path.write_bytes(b'new concurrent occupant')

        with patch.object(remote.os, 'rename', substitute):
            result = delete(path)['results'][0]
        assert not result['ok']
        preserved = guard(path) / 'entry' if conflict else path
        assert preserved.lstat().st_ino == replacement_id
        if kind == 'file':
            assert preserved.read_bytes() == content
        elif kind == 'link':
            assert preserved.is_symlink() and (root / 'kept').read_bytes() == content
        elif kind == 'directory':
            assert (preserved / 'kept').read_bytes() == content
        if conflict:
            assert result['recovery_path'] == str(guard(path))
            assert path.read_bytes() == b'new concurrent occupant'
            assert guard(path).stat().st_mode & 0o777 == 0o700
        else:
            assert not guard(path).exists()


@settings(max_examples=75)
@given(st.binary(min_size=1, max_size=1024), st.integers(0, 4))
def test_public_name_recreation_after_detach_is_never_unlinked(content, aliases):
    with tempfile.TemporaryDirectory(prefix='seedharbor-stage-') as directory:
        root = Path(directory).resolve()
        path = root / 'target'
        path.write_bytes(b'approved')
        for i in range(aliases):
            os.link(path, root / f'alias-{i}')
        rename = os.rename

        def recreate(src, dst, **kwargs):
            rename(src, dst, **kwargs)
            path.write_bytes(content)

        with patch.object(remote.os, 'rename', recreate):
            row = delete(path)['results'][0]
        assert row['ok'] and path.read_bytes() == content
        assert row['stat']['after_unlink']['nlink'] == aliases
        assert not guard(path).exists()
        for i in range(aliases):
            peer = root / f'alias-{i}'
            assert peer.read_bytes() == b'approved' and peer.stat().st_nlink == aliases


@pytest.mark.parametrize('phase', ['intent', 'detach', 'unlink', 'retire'])
def test_process_exit_leaves_discoverable_guard_and_no_false_completion(tmp_path, phase):
    path = tmp_path.resolve() / 'target'
    path.write_bytes(b'approved')
    item = approved(path)
    code = '''
import json, os, sys
from qbclean import remote
item, phase = json.loads(sys.argv[1]), sys.argv[2]
real_fsync, real_rename, real_unlink, real_rmdir = os.fsync, os.rename, os.unlink, os.rmdir
def fsync(fd):
    real_fsync(fd)
    if phase == 'intent': os._exit(91)
def rename(*args, **kwargs):
    real_rename(*args, **kwargs)
    if phase == 'detach': os._exit(91)
def unlink(*args, **kwargs):
    real_unlink(*args, **kwargs)
    if phase == 'unlink': os._exit(91)
def rmdir(*args, **kwargs):
    if phase == 'retire': os._exit(91)
    real_rmdir(*args, **kwargs)
os.fsync, os.rename, os.unlink, os.rmdir = fsync, rename, unlink, rmdir
remote.checked_file(item, [os.path.dirname(item['path'])], [], remove=True)
'''
    result = subprocess.run([sys.executable, '-c', code, json.dumps(item), phase], capture_output=True, timeout=15)
    assert result.returncode == 91, result.stderr
    assert guard(path).is_dir()
    row, = remote.inspect_outcomes([str(path)])['results']
    assert row['status'] == 'recovery' and row['recovery_path'] == str(guard(path))
    report, op = report_for(path)
    assert not operations.reconcile(report, lambda: [], remote.inspect_outcomes, lambda: None)
    assert op['pending'] == [str(path)] and report['deleted_files'] == []
    assert report['recovery_paths'] == {str(path): str(guard(path))}
    # Neither a new delete request nor an orphan scan may consume recovery data.
    assert not delete(path, item)['results'][0]['ok']
    scan = remote.scan([str(path.parent)], [])
    assert str(guard(path)) in scan['skipped']
    assert not any(f['path'].startswith(str(guard(path))) for f in scan['files'])
    staged = guard(path) / 'entry'
    if phase == 'detach':
        assert staged.read_bytes() == b'approved'
        os.rename(staged, path)  # Simulate explicit user recovery with no occupant.
    guard(path).rmdir()
    assert operations.reconcile(report, lambda: [], remote.inspect_outcomes, lambda: None)
    assert not report['recovery_paths']
    assert report['deleted_files'] == ([str(path)] if phase in ('unlink', 'retire') else [])


@pytest.mark.parametrize('call', range(1, 6))
def test_fsync_error_never_loses_an_unverified_file(tmp_path, monkeypatch, call):
    path = tmp_path.resolve() / 'target'
    path.write_bytes(b'approved')
    original, count = os.fsync, 0

    def fault(fd):
        nonlocal count
        count += 1
        if count == call:
            raise OSError(errno.EIO, 'injected sync failure')
        return original(fd)

    monkeypatch.setattr(remote.os, 'fsync', fault)
    result = delete(path)['results'][0]
    assert not result['ok']
    if call <= 3:
        assert path.read_bytes() == b'approved'
    else:
        # Removal happened; keep an uncertain receipt for read-only accounting.
        assert 'recovery_path' in result
        assert remote.inspect_outcomes([str(path)])['results'][0]['status'] == 'missing'
    assert not guard(path).exists()


@pytest.mark.parametrize('kind', ['file', 'link', 'directory'])
def test_fallback_restore_never_overwrites_existing_destination(tmp_path, monkeypatch, kind):
    root = tmp_path.resolve()
    path = root / 'target'
    path.write_bytes(b'concurrent occupant')
    stage = root / 'stage'
    stage.mkdir()
    entry = stage / 'entry'
    if kind == 'directory':
        entry.mkdir()
    elif kind == 'link':
        entry.symlink_to(path)
    else:
        entry.write_bytes(b'preserved')
    monkeypatch.setattr(ctypes, 'CDLL', lambda *a, **k: object())
    src, dst = os.open(stage, os.O_RDONLY | os.O_DIRECTORY), os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            remote.restore_entry(src, dst, path.name)
        assert path.read_bytes() == b'concurrent occupant' and entry.lstat()
        path.unlink()
        if kind == 'directory':
            with pytest.raises(OSError):
                remote.restore_entry(src, dst, path.name)
            assert entry.is_dir()
        else:
            remote.restore_entry(src, dst, path.name)
            assert not entry.exists() and not entry.is_symlink()
            assert path.is_symlink() if kind == 'link' else path.read_bytes() == b'preserved'
    finally:
        os.close(src)
        os.close(dst)


@pytest.mark.parametrize('nonempty', [False, True])
def test_substituted_directory_is_restored_without_removing_its_contents(tmp_path, monkeypatch, nonempty):
    root = tmp_path.resolve()
    path, replacement = root / 'target', root / 'replacement'
    path.mkdir(); replacement.mkdir()
    if nonempty:
        (replacement / 'keep').write_bytes(b'not approved')
    expected = replacement.stat().st_ino
    item = approved(path)
    rename = os.rename

    def substitute(src, dst, **kwargs):
        path.rmdir()
        os.replace(replacement, path)
        rename(src, dst, **kwargs)

    monkeypatch.setattr(remote.os, 'rename', substitute)
    with pytest.raises(ValueError):
        remote.remove_empty_directory(item, [str(root)], [])
    assert path.stat().st_ino == expected and not guard(path).exists()
    if nonempty:
        assert (path / 'keep').read_bytes() == b'not approved'


def test_nonempty_approved_directory_is_restored(tmp_path):
    root = tmp_path.resolve()
    folder = root / 'target'
    folder.mkdir()
    (folder / 'keep').write_bytes(b'data')
    with pytest.raises(OSError):
        remote.remove_empty_directory(approved(folder), [str(root)], [])
    assert (folder / 'keep').read_bytes() == b'data' and not guard(folder).exists()


def test_staging_symlink_is_not_followed_or_reused(tmp_path):
    root = tmp_path.resolve()
    path = root / 'target'
    path.write_bytes(b'approved')
    kept = root / 'keep'; kept.mkdir()
    guard(path).symlink_to(kept, target_is_directory=True)
    assert 'recovery_path' in delete(path)['results'][0]
    assert path.read_bytes() == b'approved' and not list(kept.iterdir())


@pytest.mark.parametrize('operation', ['rename', 'unlink'])
def test_syscall_error_after_success_is_accounted_without_replaying(tmp_path, monkeypatch, operation):
    path = tmp_path.resolve() / 'target'
    path.write_bytes(b'approved')
    original = getattr(os, operation)
    calls = 0

    def completed_then_failed(*args, **kwargs):
        nonlocal calls
        calls += 1
        original(*args, **kwargs)
        raise OSError(errno.EIO, 'reply lost after mutation')

    monkeypatch.setattr(remote.os, operation, completed_then_failed)
    row = delete(path)['results'][0]
    assert not row['ok'] and calls == 1
    if operation == 'rename':
        assert path.read_bytes() == b'approved' and not guard(path).exists()
    else:
        assert row['recovery_path'] and not path.exists()
        report, _ = report_for(path)
        assert operations.reconcile(report, lambda: [], remote.inspect_outcomes, lambda: None)
        assert report['deleted_files'] == [str(path)] and calls == 1


def test_staging_cannot_be_deleted_even_with_explicit_scope_override(tmp_path):
    root = tmp_path.resolve()
    stage = root / (remote.STAGING_PREFIX + 'manual')
    stage.mkdir()
    path = stage / 'entry'
    path.write_bytes(b'preserve')
    with pytest.raises(ValueError, match='扫描范围'):
        remote.checked_file(approved(path), [str(root)], [], remove=True, approved_paths=[str(path)])
    assert path.read_bytes() == b'preserve'


def test_nonprivate_staging_permissions_stop_before_rename(tmp_path, monkeypatch):
    path = tmp_path.resolve() / 'target'
    path.write_bytes(b'approved')
    mkdir = os.mkdir

    def permissive(*args, **kwargs):
        mkdir(*args, **kwargs)
        os.chmod(args[0], 0o777, dir_fd=kwargs.get('dir_fd'))

    monkeypatch.setattr(remote.os, 'mkdir', permissive)
    row = delete(path)['results'][0]
    assert not row['ok'] and '私有' in row['error']
    assert path.read_bytes() == b'approved' and not guard(path).exists()
