import copy
import time

import pytest

from qbclean.treemap import DiskTree
from test_server import context
from test_engine import fixture_snapshot


def row(path, amount, ino=1, refs=(), dev=1):
    return dict(path=path, allocated=amount, size=amount*2, dev=dev, ino=ino, kind='file', refs=list(refs), nlink=1)


def view(rows, roots=('/data',), complete=True):
    return dict(disk_scanned=True, files_complete=complete, disk_files=rows, roots=list(roots))


def test_directory_areas_are_additive_and_hardlinks_count_once():
    rows = [row('/data/keep/a.mkv', 100, refs=['a']), row('/data/other/link.mkv', 100, refs=['b']),
            row('/data/other/orphan.mkv', 30, ino=2), row('/data/empty', 0, ino=3)]
    tree = DiskTree(view(rows))
    root = tree.browse('/data')
    assert root['node']['allocated'] == 130
    assert sum(n['allocated'] for n in root['items']) == 130
    assert root['node']['usage'] == dict(reused=100, seeded=0, unlinked=30, unknown=0)
    link = tree.browse('/data/other/link.mkv')['node']
    assert link['allocated'] == 0 and link['actual_allocated'] == 100
    assert link['counted_at'] == '/data/keep/a.mkv' and link['refs'] == ['a', 'b']
    assert len(tree.browse('/data/other')['items']) == 2
    assert tree.browse()['node']['allocated'] == 130


@pytest.mark.parametrize('root', ['/volume1/downloads', '/Volumes/Disk', 'D:/', 'D:/Downloads', '//NAS/Share/'])
def test_portable_roots_and_normalized_breadcrumbs(root):
    path = root.rstrip('/')+'/nested/file.mkv'
    tree = DiskTree(view([row(path, 123)], [root]))
    assert tree.browse()['node']['allocated'] == 123
    leaf = tree.browse(path)
    assert [c['name'] for c in leaf['breadcrumbs']][-2:] == ['nested', 'file.mkv']


def test_incomplete_references_and_zero_size_are_not_marked_reclaimable():
    tree = DiskTree(view([row('/data/a', 0), row('/data/b', 4096, ino=2)], complete=False))
    assert tree.browse('/data')['node']['usage']['unknown'] == 4096
    assert len(tree.browse('/data')['items']) == 2 and len(tree.browse('/data')['tiles']) == 1


def test_bounded_tiles_preserve_area_and_list_search_can_reach_small_files():
    rows = [row(f'/data/{i:04d}', i+1, ino=i+1) for i in range(1000)]
    tree = DiskTree(view(rows))
    result = tree.browse('/data')
    assert len(result['tiles']) == 301 and len(result['items']) == 100
    assert sum(r['allocated'] for r in result['tiles']) == sum(r['allocated'] for r in rows)
    assert result['tiles'][-1]['aggregate']
    assert tree.browse('/data', query='0000')['items'][0]['name'] == '0000'
    assert tree.browse('/data', offset=900)['total'] == 1000
    assert tree.browse('/data', offset=999999)['offset'] == 900


def test_same_inode_on_different_disks_counts_separately_and_paths_deduplicate():
    rows = [row('/data/a', 10), row('/disk/b', 20, dev=2), row('/data/a', 10)]
    assert DiskTree(view(rows, ['/data', '/data/a-parent', '/disk'])).browse()['node']['allocated'] == 30


def test_nested_previews_remain_additive_and_bounded():
    rows = [row(f'/data/group{i:02d}/file{j:02d}', j+1, ino=i*100+j+1) for i in range(60) for j in range(40)]
    result = DiskTree(view(rows)).browse('/data')
    assert len(result['tiles']) == 60
    previews = [tile for tile in result['tiles'] if tile.get('preview')]
    assert sum(len([n for n in tile['preview'] if not n.get('aggregate')]) for tile in previews) <= 900
    for tile in previews:
        assert sum(n['allocated'] for n in tile['preview']) == tile['allocated']
        aggregate = tile['preview'][-1]
        assert aggregate['aggregate'] and aggregate['browse_path'] == tile['path']


def test_few_roots_use_preview_budget_to_show_more_than_a_handful_of_folders():
    rows = [row(f'/data/group{i:03d}/file', i+1, ino=i+1) for i in range(504)]
    root = DiskTree(view(rows)).browse()['tiles'][0]
    assert len(root['preview']) == 301
    assert root['preview'][-1]['offset'] == 300
    assert sum(item['allocated'] for item in root['preview']) == root['allocated']


def test_unknown_or_outside_paths_do_not_read_filesystem():
    tree = DiskTree(view([row('/outside/secret', 100)]))
    assert tree.browse()['node']['allocated'] == 0
    with pytest.raises(ValueError):
        tree.browse('/outside')
    with pytest.raises(ValueError):
        tree.browse('/data/../outside')


def test_api_reuses_index_and_invalidates_after_snapshot_change(context, monkeypatch):
    server, client, headers = context
    server.state.snapshot = fixture_snapshot()
    calls=[]
    original=server.DiskTree
    monkeypatch.setattr(server, 'DiskTree', lambda view: (calls.append(1), original(view))[1])
    assert client.get('/api/disk/tree', headers=headers).json()['node']['allocated'] == 8192
    for path in ('/data', '/data/movie.mkv'):
        assert client.get('/api/disk/tree', params={'path':path}, headers=headers).status_code == 200
    assert len(calls) == 1
    snap = copy.deepcopy(server.state.snapshot)
    snap['disk']['files'].pop()
    server.state.snapshot, server.state.view_cache = snap, None
    assert client.get('/api/disk/tree', headers=headers).json()['node']['allocated'] == 4096
    assert len(calls) == 2
