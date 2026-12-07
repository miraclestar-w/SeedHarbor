import copy
import os
import pytest
from qbclean.engine import make_plan
from qbclean.models import Policy, Selection
from qbclean.remote import scan, record, dispatch, remove_empty_directory, resolve_references
from qbclean.qbit import task_fingerprint
from test_engine import fixture_snapshot, A, B


def setup_disk(root):
    root = root.resolve()
    directory = root/'release'/'sub';directory.mkdir(parents=True)
    (directory/'video.mkv').write_bytes(b'video')
    (root/'keep.mkv').write_bytes(b'keep')
    (root/'unrelated-empty').mkdir()
    snapshot = fixture_snapshot(False)
    for task in snapshot['torrents']:
        task.update(save_path=str(root), content_path=str(directory/'video.mkv') if task['hash']==A else str(root/'keep.mkv'))
    snapshot['files'] = {A: [{'name': 'release/sub/video.mkv', 'size': 5}], B: [{'name':'keep.mkv','size':4}]}
    snapshot['disk'] = scan([str(root)], [])
    return snapshot


def test_only_affected_empty_parents_are_planned_deepest_first(tmp_path):
    s = setup_disk(tmp_path)
    plan = make_plan(s, Policy(), Selection(hashes=[A], delete_task_files=True), reference_resolver=resolve_references)
    assert [d['path'] for d in plan['directories']] == [str(tmp_path/'release'/'sub'), str(tmp_path/'release')]
    assert make_plan(s, Policy(), Selection(hashes=[A]))['directories'] == []


def test_parent_with_retained_reference_is_never_planned_even_if_file_missing(tmp_path):
    s = setup_disk(tmp_path)
    s['files'][B] = [{'name': 'release/missing.mkv', 'size': 1}]
    plan = make_plan(s, Policy(), Selection(hashes=[A], delete_task_files=True), reference_resolver=resolve_references)
    assert [d['path'] for d in plan['directories']] == [str(tmp_path/'release'/'sub')]


def test_empty_directory_remove_refuses_root_nonempty_symlink_and_identity_change(tmp_path):
    root = tmp_path.resolve();folder=root/'folder';folder.mkdir()
    item=record(str(folder), folder.stat())
    (folder/'keep').write_bytes(b'keep')
    with pytest.raises(OSError):remove_empty_directory(item,[str(root)],[])
    with pytest.raises(ValueError):remove_empty_directory(record(str(root),root.stat()),[str(root)],[])
    with pytest.raises(ValueError):remove_empty_directory({**item,'ino':-1},[str(root)],[])
    alias=root/'alias';alias.symlink_to(folder,target_is_directory=True)
    with pytest.raises(ValueError):remove_empty_directory({**item,'path':str(alias)},[str(root)],[])
    (folder/'keep').unlink()
    remove_empty_directory(item,[str(root)],[])
    assert not folder.exists() and root.exists()


@pytest.mark.parametrize('new_file', [False, True])
def test_execution_removes_only_empty_approved_directories(tmp_path, monkeypatch, new_file):
    import importlib
    monkeypatch.setenv('QBCLEAN_DATA',str(tmp_path/'local'))
    from qbclean import server
    importlib.reload(server)
    root=tmp_path/'nas';root.mkdir()
    s=setup_disk(root)
    server.state.snapshot=s;server.state.policy=Policy()
    class QB:
        def __init__(self,*_):self.current=copy.deepcopy(s['torrents'])
        def overview(self):return copy.deepcopy(s)
        def infos(self):return self.current
        def read_files(self,*_):return copy.deepcopy(s['files'])
        def delete_tasks(self,hashes):self.current=[t for t in self.current if t['hash'] not in hashes]
        def close(self):pass
    class NAS:
        def __init__(self,*_):pass
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def run(self,req):
            if new_file and req['op']=='delete':
                (root/'release'/'sub'/'new.txt').write_bytes(b'new')
            return dispatch(req)
    monkeypatch.setattr(server,'QBClient',QB);monkeypatch.setattr(server,'NASClient',NAS)
    plan=make_plan(s,server.state.policy,Selection(hashes=[A],delete_task_files=True),reference_resolver=resolve_references)
    plan.update(id='local-test',task_fingerprint=task_fingerprint(s['torrents']),reference_digest=server.refs_digest(s,server.state.policy))
    server.execute_plan(plan,lambda *a:None)
    assert (root/'unrelated-empty').is_dir() and (root/'keep.mkv').is_file()
    assert not (root/'release'/'sub'/'video.mkv').exists()
    assert (root/'release').exists()==new_file
    assert len(server.state.report['removed_directories'])==(0 if new_file else 2)
    assert len(server.state.report['kept_directories'])==(2 if new_file else 0)
