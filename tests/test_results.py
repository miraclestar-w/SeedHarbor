import copy
import os
import pytest
from qbclean import results, remote


def volume(available=200, **updates):
    return {'path': '/disk', 'dev': 1, 'fsid': 'abc', 'total': 1000, 'available': available, 'checked_at': 10, **updates}


@pytest.mark.parametrize('after,delta,status', [(volume(300),100,'measured'), (volume(150),-50,'measured'),
    (volume(200),0,'measured'), (volume(300,total=2000),None,'partial'), (volume(300,fsid='other'),None,'partial')])
def test_space_is_signed_net_change_only_for_same_filesystem(after, delta, status):
    summary = results.space_summary({'space': {'before': {'volumes': [volume()]}, 'after': {'volumes': [after]}}})
    assert summary['net_change'] == delta and summary['status'] == status


def test_partial_space_cannot_claim_a_complete_net_change():
    assert results.space_summary({})['net_change'] is None
    value = results.space_summary({'space': {'before': {'volumes': [volume()], 'errors': [{'path': '/other'}]}, 'after': {'volumes': [volume(300)]}}})
    assert value['net_change'] is None and value['volumes'][0]['change'] == 100


def test_verification_preserves_history_and_only_reads_explicit_paths():
    report = {'removed_tasks': ['qb', 'tr:hash'], 'deleted_files': ['/a', '/b'], 'removed_directories': ['/folder']}
    original = copy.deepcopy(report)
    def paths(items):
        assert items == ['/a', '/b', '/folder']
        return {'results': [{'path': '/a', 'status': 'missing'}, {'path': '/b', 'status': 'present'}, {'path': '/folder', 'status': 'missing'}]}
    value = results.verification(report, lambda: [{'hash': 'tr:hash'}], paths)
    assert value['status'] == 'changed' and value['present'] == 2 and value['absent'] == 3
    assert report == original


def test_unavailable_reads_are_unknown_not_absent():
    def offline(*_): raise TimeoutError()
    value = results.verification({'removed_tasks': ['a'], 'deleted_files': ['/a']}, offline, offline)
    assert value['unknown'] == 2 and value['absent'] == 0 and value['status'] == 'unavailable'
    value = results.verification({'deleted_files': ['/a']}, offline, lambda _: {'results': []})
    assert value['unknown'] == 1


@pytest.mark.skipif(os.name == 'nt', reason='POSIX worker tested on POSIX; Windows worker has separate handle tests')
def test_space_sampling_and_capacity_do_not_walk_or_read_content(tmp_path, monkeypatch):
    root = tmp_path.resolve();a = root/'a';a.mkdir();b = root/'b';b.mkdir()
    file = a/'movie';file.write_bytes(b'abc')
    item = remote.record(str(file), file.stat())
    monkeypatch.setattr(remote.os, 'walk', lambda *_a, **_k: pytest.fail('must not enumerate'))
    monkeypatch.setattr(remote, 'torrent_hashes', lambda *_: pytest.fail('must not read content'))
    first = remote.filesystem_space([item, item])
    assert len(first['volumes']) == 1 and not first['errors']
    file.unlink();a.rmdir()
    later = remote.filesystem_space(first['volumes'], resample=True)
    assert len(later['volumes']) == 1 and not later['errors']
    capacity = remote.dispatch({'op': 'capacity', 'paths': [str(root), str(b)]})
    assert len(capacity['volumes']) == 1
    assert set(capacity['volumes'][0]['directories']) == {str(root), str(b)}


@pytest.mark.skipif(os.name == 'nt', reason='POSIX worker')
def test_capacity_failure_is_visible_and_symlink_not_followed(tmp_path):
    root = tmp_path.resolve();link = root/'link';link.symlink_to(root, target_is_directory=True)
    value = remote.dispatch({'op': 'capacity', 'paths': [str(link), str(root/'missing')]})
    assert not value['volumes'] and len(value['errors']) == 2

def test_failed_resample_does_not_present_old_net_delta_as_current():
    value = results.space_summary({'space': {'before': {'volumes': [volume()]},
        'after': {'volumes': [volume(300)]}, 'error': 'offline'}})
    assert value['net_change'] is None and value['status'] == 'partial'
