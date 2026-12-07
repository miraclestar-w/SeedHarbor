"""Native Win32 safety checks run in the Windows CI job, using temporary files."""
import os
import subprocess
import sys
import types
import pytest
from qbclean.ssh import worker_source

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Requires native Windows file handles')


@pytest.fixture
def worker():
    source = worker_source()
    module = types.ModuleType('seedharbor_paths');exec(source['paths'], module.__dict__)
    sys.modules['seedharbor_paths'] = module
    namespace = {'__name__': 'worker_test'}
    exec(source['common'], namespace);exec(source['windows'], namespace)
    return namespace


def test_scan_check_delete_and_empty_directory(worker, tmp_path):
    root = worker['validate'](str(tmp_path));directory = tmp_path/'Movie';directory.mkdir()
    chosen = directory/'Episode.MKV';chosen.write_bytes(b'film')
    kept = tmp_path/'keep';kept.write_bytes(b'keep')
    scanned = worker['scan']([root], [])
    assert not scanned['errors']
    item = next(f for f in scanned['files'] if f['path'].endswith('/episode.mkv'))
    result = worker['dispatch']({'op': 'check', 'files': [item], 'roots': [root], 'capture_space': True})
    assert result['results'][0]['ok'] and result['space']['volumes']
    result = worker['dispatch']({'op': 'delete', 'files': [item], 'roots': [root]})
    assert result['results'][0]['ok'] and not chosen.exists() and kept.exists()
    folder = next(d for d in scanned['directories'] if d['path'].endswith('/movie'))
    worker['remove_empty_directory'](folder, [root], [])
    assert not directory.exists() and tmp_path.exists()


def test_changed_and_retained_file_never_deleted(worker, tmp_path):
    path = tmp_path/'movie';path.write_bytes(b'old')
    root = worker['validate'](str(tmp_path));item = worker['scan']([root], [])['files'][0]
    with pytest.raises(ValueError, match='保留任务'):
        worker['dispatch']({'op': 'delete', 'roots': [root], 'files': [item], 'retained_paths': [item['path']]})
    path.write_bytes(b'changed content')
    with pytest.raises(ValueError): worker['checked_file'](item, [root], [], remove=True)
    assert path.exists()


def test_hardlinks_delete_in_one_batch_with_correct_remaining_metadata(worker, tmp_path):
    first, second = tmp_path/'one', tmp_path/'two'
    first.write_bytes(b'content');os.link(first, second)
    root = worker['validate'](str(tmp_path));files = worker['scan']([root], [])['files']
    assert len(files) == 2 and all(f['nlink'] == 2 for f in files)
    result = worker['dispatch']({'op': 'delete', 'roots': [root], 'files': files})
    assert all(r['ok'] for r in result['results']) and len(result['results']) == 2
    assert not first.exists() and not second.exists()


def test_junction_is_not_scanned_or_deleted_through(worker, tmp_path):
    actual = tmp_path/'actual';actual.mkdir();file = actual/'movie';file.write_bytes(b'keep')
    alias = tmp_path/'alias'
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(actual)], check=True, capture_output=True)
    try:
        root = worker['validate'](str(tmp_path))
        scan = worker['scan']([root], [])
        assert len(scan['files']) == 1 and scan['errors']
        item = {**scan['files'][0], 'path': worker['validate'](str(alias/'movie'))}
        with pytest.raises(ValueError): worker['checked_file'](item, [root], [], remove=True)
        assert file.exists()
    finally:
        alias.rmdir()


def test_nonempty_directory_and_root_remain(worker, tmp_path):
    sub = tmp_path/'folder';sub.mkdir();(sub/'keep').write_bytes(b'keep')
    root = worker['validate'](str(tmp_path));scan = worker['scan']([root], [])
    folder = next(d for d in scan['directories'] if d['path'].endswith('/folder'))
    with pytest.raises(OSError): worker['remove_empty_directory'](folder, [root], [])
    with pytest.raises(ValueError): worker['dispatch']({'op': 'scan', 'roots': [root[:3]]})
    assert (sub/'keep').exists()


def test_windows_capacity_is_deduplicated_and_counter_only(worker, tmp_path):
    sub = tmp_path/'sub';sub.mkdir()
    value = worker['capacity']([str(tmp_path), str(sub)])
    assert not value['errors'] and len(value['volumes']) == 1
    assert len(value['volumes'][0]['directories']) == 2
    assert value['volumes'][0]['total'] > value['volumes'][0]['available'] >= 0


def test_windows_diagnostic_does_not_enumerate_or_modify_files(worker, tmp_path, monkeypatch):
    item = tmp_path/'keep';item.write_bytes(b'unchanged')
    def forbidden(*args, **kwargs):
        raise AssertionError('diagnosis must not enumerate')
    monkeypatch.setattr(os, 'scandir', forbidden)
    result = worker['dispatch']({'op':'diagnose','paths':[str(tmp_path),str(item),str(tmp_path/'missing'),'relative']})
    assert [r['status'] for r in result['results']] == ['ok','not_directory','missing','invalid']
    assert item.read_bytes() == b'unchanged'
