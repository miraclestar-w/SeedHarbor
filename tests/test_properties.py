"""Generated invariants with independent oracles; no live clients or filesystems."""
from hypothesis import given, strategies as st
import pytest

from qbclean import cache, engine, operations, results, updates
from qbclean.cross_seed import reference_groups
from qbclean.models import Policy, Selection, Thresholds
from qbclean.paths import PathIndex, mapped, normalize, within
from qbclean.treemap import DiskTree
from qbclean import disk_scope


component = st.text(alphabet='abCD012_电影', min_size=1, max_size=8)
paths = st.builds(lambda root, parts: root + '/'.join(parts),
                 st.sampled_from(['/data/', 'D:/data/', '//nas/share/']),
                 st.lists(component, min_size=0, max_size=5))


def contains(path, root):
    # Component equality oracle, independent of bisect and textual startswith.
    child, parent = normalize(path).rstrip('/').split('/'), normalize(root).rstrip('/').split('/')
    return child[:len(parent)] == parent


@given(st.lists(paths, max_size=35), paths)
def test_path_index_matches_component_oracle(roots, path):
    index = PathIndex(roots)
    assert index.covers(path) == any(contains(path, root) for root in roots)
    assert index.has_descendant(path) == any(contains(root, path) for root in roots)
    assert normalize(normalize(path)) == normalize(path)
    assert PathIndex(roots + roots).keys == index.keys


@given(st.lists(component, min_size=1, max_size=6))
def test_windows_mapping_preserves_case_and_cannot_match_sibling(parts):
    path = 'D:/Downloads/' + '/'.join(parts)
    mappings = [{'from': 'd:/downloads', 'to': '/nas/media'},
                {'from': 'd:/downloads/specific', 'to': '/nas/other'}]
    assert mapped(path, mappings) == '/nas/media/' + '/'.join(parts)
    assert not within(path.replace('Downloads/', 'Downloads2/'), 'd:/downloads')


@st.composite
def graphs(draw):
    task_count = draw(st.integers(1, 7))
    file_count = draw(st.integers(1, 10))
    hashes = [f'{i:040x}' for i in range(task_count)]
    rows, refs, inventory = [], {}, {h: set() for h in hashes}
    for i in range(file_count):
        owners = draw(st.sets(st.sampled_from(hashes), min_size=1))
        inode = draw(st.one_of(st.none(), st.integers(0, 4)))
        amount = draw(st.integers(0, 65536))
        path = f'/data/f{i}.bin'
        rows.append({'path': path, 'kind': 'file', 'dev': 1, 'ino': inode,
                     'size': amount, 'allocated': amount, 'nlink': 1})
        refs[path] = owners
        for h in owners:
            inventory[h].add((path, amount))
    # All observed aliases plus optional links outside the scanned inventory.
    outside = draw(st.booleans())
    for row in rows:
        row['nlink'] = (sum(r['ino'] == row['ino'] for r in rows) if row['ino'] is not None else 1) + outside
    return hashes, rows, refs, inventory


def identity(row):
    return ('disk', row['dev'], row['ino']) if row.get('ino') is not None and row.get('dev') is not None else ('name', row['path'])


def allocation_oracle(rows):
    groups = {}
    for row in rows:
        groups.setdefault(identity(row), []).append(row)
    reclaim = held = logical = 0
    for aliases in groups.values():
        amount = max(r.get('allocated', r['size']) for r in aliases)
        names = {r['path'] for r in aliases}
        logical += sum(max(r['size'] for r in aliases if r['path'] == path) for path in names)
        if len(names) >= max(r.get('nlink', 1) for r in aliases):
            reclaim += amount
        else:
            held += amount
    return {'estimated_reclaim': reclaim, 'retained_by_hardlinks': held, 'logical_deleted': logical}


@given(graphs(), st.data())
def test_allocation_is_order_independent_and_duplicate_safe(graph, data):
    _, rows, _, _ = graph
    order = data.draw(st.permutations(rows))
    expected = allocation_oracle(rows)
    assert engine.storage_estimate(order) == expected
    assert engine.storage_estimate([*order, *rows]) == expected


@given(st.integers(1, 65536), st.integers(2, 10), st.integers(2, 20))
def test_repeated_path_never_counts_as_additional_hardlink(amount, links, repeats):
    row = dict(path='/data/a', dev=1, ino=1, size=amount, allocated=amount, nlink=links)
    assert engine.storage_estimate([row] * repeats)['estimated_reclaim'] == 0


def component_oracle(hashes, rows, refs):
    groups = [{h} for h in hashes]
    physical = {}
    for row in rows:
        physical.setdefault(identity(row), set()).update(refs[row['path']])
    for edge in [*refs.values(), *physical.values()]:
        joined = set(edge)
        touching = [g for g in groups if g & edge]
        for group in touching:
            joined |= group
            groups.remove(group)
        groups.append(joined)
    return {frozenset(g) for g in groups}


@given(graphs(), st.data())
def test_reference_groups_equal_graph_components_and_accounting(graph, data):
    hashes, rows, refs, inventory = graph
    tasks = [{'hash': h} for h in data.draw(st.permutations(hashes))]
    groups = reference_groups({'torrents': tasks}, refs, data.draw(st.permutations(rows)), inventory)['groups']
    assert {frozenset(g['hashes']) for g in groups} == component_oracle(hashes, rows, refs)
    for group in groups:
        owned = [row for row in rows if refs[row['path']] & set(group['hashes'])]
        expected = allocation_oracle(owned)
        assert {k: group[k] for k in expected} == expected
        assert group['allocated'] == expected['estimated_reclaim'] + expected['retained_by_hardlinks']


@given(graphs())
def test_site_and_treemap_space_use_same_physical_identity(graph):
    hashes, rows, refs, _ = graph
    files = [{**r, 'refs': sorted(refs[r['path']])} for r in rows]
    sites = engine.site_storage(files, {h: ['station'] for h in hashes})
    tree = DiskTree({'disk_scanned': True, 'files_complete': True, 'roots': ['/data'], 'disk_files': files})
    expected = allocation_oracle(rows)
    total = expected['estimated_reclaim'] + expected['retained_by_hardlinks']
    assert tree.nodes['']['allocated'] == sites['station']['allocated'] == total
    for node in tree.nodes.values():
        assert sum(node['usage'].values()) == node['allocated']
        if node['directory']:
            assert node['allocated'] == sum(tree.nodes[p]['allocated'] for p in node['children'])


def snapshot_from_graph(graph):
    hashes, rows, refs, inventory = graph
    snapshot = {'captured_at': 1800000000, 'files_complete': True, 'trackers': [],
                'disk': {'roots': ['/data'], 'files': rows, 'errors': []}, 'files': {}, 'torrents': []}
    for h in hashes:
        snapshot['torrents'].append({'hash': h, 'name': h, 'save_path': '/data',
                                    'progress': 1, 'state': 'stalledUP', 'size': 100})
        snapshot['files'][h] = [{'name': p.removeprefix('/data/'), 'size': size} for p, size in sorted(inventory[h])]
        if not snapshot['files'][h]:
            snapshot['files'][h] = [{'name': f'missing-{h}', 'size': 1}]
    return snapshot


@given(graphs(), st.data())
def test_cleanup_never_deletes_retained_references_and_protection_is_monotone(graph, data):
    hashes, rows, refs, _ = graph
    selected = data.draw(st.sets(st.sampled_from(hashes), min_size=1))
    snapshot = snapshot_from_graph(graph)
    policy = Policy(include_cross_seed=True, defaults=Thresholds(protect_days=0))
    def plan(chosen):
        return engine.make_plan(snapshot, policy, Selection(hashes=sorted(chosen), delete_task_files=True),
                                reference_resolver=lambda paths: [{'path': p, 'status': 'file', 'target': p} for p in paths])
    result = plan(selected)
    actual = {r['path'] for r in result['files']}
    expected = {p for p, owners in refs.items() if owners and owners <= selected}
    assert actual == expected
    assert all(not refs[p] - selected for p in actual)
    assert result['stats'] == allocation_oracle([r for r in rows if r['path'] in actual])
    assert actual <= {r['path'] for r in plan(set(hashes))['files']}


@given(st.lists(st.integers(0, 12), min_size=1, max_size=60), st.sets(st.integers(0, 12)), st.booleans())
def test_preflight_index_equals_bruteforce(bases, selected_roots, windows):
    prefix = 'D:/data' if windows else '/data'
    tasks = [{'hash': str(i), 'save_path': f'{prefix}/{base}'} for i, base in enumerate(bases)]
    snapshot = {'torrents': tasks, 'files': {str(i): [{'name': 'f'}] for i in range(len(tasks))},
                'disk': {'roots': [prefix], 'files': [], 'errors': []}}
    plan = {'files': [{'path': f'{prefix}/{r}/f'} for r in selected_roots], 'hashes': ['0']}
    expected = [t for t in tasks if t['hash'] == '0' or any(contains(f['path'], t['save_path']) for f in plan['files'])] if plan['files'] else []
    assert engine.preflight_tasks(snapshot, Policy(), plan) == expected


@given(st.sets(st.integers(0, 20)), st.sets(st.integers(0, 20)), st.sets(st.integers(0, 20)))
def test_disk_delta_is_idempotent_and_only_changes_explicit_rows(original, changed, removed):
    old = {'files': [{'path': f'/data/{i}', 'size': 1} for i in sorted(original)]}
    delta = {'delta': True, 'files': [{'path': f'/data/{i}', 'size': 2} for i in sorted(changed)],
             'removed': [f'/data/{i}' for i in removed]}
    merged = cache.merge_disk(old, delta)
    # Inventory row order is not part of the cache contract.
    again = cache.merge_disk(merged, delta)
    assert {r['path']: r for r in again['files']} == {r['path']: r for r in merged['files']}
    assert {r['path']: r['size'] for r in merged['files']} == {
        f'/data/{i}': 2 if i in changed else 1 for i in (original - removed) | changed}


@given(st.sampled_from(['hash', 'added_on', 'name', 'save_path', 'content_path', 'download_path', 'size', 'total_size', 'progress', 'edit_date']),
       st.integers(1, 100000))
def test_identity_change_never_reuses_file_details(field, value):
    task = {'hash': 'a', 'state': 'stalledUP', 'progress': 1}
    task.update({k: 0 for k in ('added_on', 'size', 'total_size', 'edit_date')})
    task.update({k: '' for k in ('name', 'save_path', 'content_path', 'download_path')})
    previous = {'torrents': [task], 'files': {'a': [{'name': 'f'}]}, 'file_checked_at': {'a': 123}}
    current = {**task, field: value + 1 if isinstance(task.get(field), int) else str(value)}
    merged = cache.merge_snapshot({'torrents': [current]}, previous)
    assert not merged['files'] and not merged['files_complete']


@given(st.integers(1, 10**9), st.integers(0, 10**15), st.text(max_size=40))
def test_counter_and_label_changes_reuse_cache_without_refreshing_its_age(checked_at, uploaded, label):
    task = {'hash': 'a', 'progress': 1, 'state': 'stalledUP', 'save_path': '/data'}
    previous = {'torrents': [task], 'files': {'a': [{'name': 'movie'}]}, 'details': {'a': []},
                'file_checked_at': {'a': checked_at}, 'tracker_checked_at': {'a': checked_at}}
    fresh = {'torrents': [{**task, 'uploaded': uploaded, 'tags': label, 'state': 'uploading'}]}
    merged = cache.merge_snapshot(fresh, previous)
    assert merged['files'] == previous['files'] and merged['details'] == previous['details']
    assert merged['file_checked_at']['a'] == merged['tracker_checked_at']['a'] == checked_at


@given(st.integers(0, 10**12), st.integers(0, 10**12), st.booleans(), st.booleans())
def test_volume_delta_requires_same_filesystem_and_complete_measurements(before, after, same, error):
    volume = dict(path='/data', dev=1, fsid='one', total=10**12, available=before, checked_at=1)
    final = {**volume, 'available': after, 'fsid': 'one' if same else 'two'}
    summary = results.space_summary({'space': {'before': {'volumes': [volume]}, 'after': {'volumes': [final]}, 'error': 'offline' if error else ''}})
    assert summary['net_change'] == (after - before if same and not error else None)


@given(st.lists(st.sampled_from(['missing', 'present', 'unknown', 'omitted']), min_size=1, max_size=30))
def test_reconciliation_only_confirms_observed_absence_and_is_repeatable(statuses):
    names = [f'/data/{i}' for i in range(len(statuses))]
    report = dict(removed_tasks=[], deleted_files=[], removed_directories=[], skipped=[])
    op = operations.begin(report, 'files', names, lambda: None)
    def reader(paths):
        return {'results': [{'path': p, 'status': statuses[names.index(p)], 'file': {}}
                            for p in paths if statuses[names.index(p)] != 'omitted']}
    for _ in range(3):
        operations.reconcile(report, lambda: pytest.fail('unexpected task read'), reader, lambda: None)
        assert set(report['deleted_files']) == {p for p, s in zip(names, statuses) if s == 'missing'}
        assert set(op['pending']) == {p for p, s in zip(names, statuses) if s in {'unknown', 'omitted'}}
        assert len(report['deleted_files']) == len(set(report['deleted_files']))
        assert len(report['skipped']) == statuses.count('present')


@given(st.lists(st.tuples(st.integers(1, 20), st.one_of(st.none(), st.integers(0, 50))), min_size=1, max_size=30), st.booleans())
def test_release_choice_is_order_independent_and_respects_channel(versions, prereleases):
    from test_updates import release
    versions = set(versions)
    rows = [release(f'1.{minor}.0' + (f'rc{rc}' if rc is not None else '')) for minor, rc in versions]
    valid = [(minor, rc) for minor, rc in versions if prereleases or rc is None]
    expected = max(valid, key=lambda v: (v[0], v[1] is None, v[1] or 0)) if valid else None
    chosen = updates.select_release(rows, '1.0.0', prereleases, 'windows', 'x64')
    assert chosen == updates.select_release(rows[::-1], '1.0.0', prereleases, 'windows', 'x64')
    assert (chosen['version'] if chosen else None) == (f'1.{expected[0]}.0' + (f'rc{expected[1]}' if expected[1] is not None else '') if expected else None)


scope_dirs = ['/data', '/data/a', '/data/a/b', '/data/c', '/other', '/other/a']
scope_sets = st.sets(st.sampled_from(scope_dirs))


@given(scope_sets, scope_sets, scope_sets, scope_sets)
def test_scope_changes_preserve_measured_intersection_and_scan_exact_additions(old_roots, old_excludes, roots, excludes):
    universe = {p + '/file' for p in scope_dirs}
    def included(roots, excludes):
        return {p for p in universe if any(contains(p, r) for r in roots) and not any(contains(p, e) for e in excludes)}
    before, after = included(old_roots, old_excludes), included(roots, excludes)
    disk = {'roots': sorted(old_roots), 'excludes': sorted(old_excludes), 'files': [{'path': p} for p in sorted(before)]}
    projection = disk_scope.project(disk, sorted(roots), sorted(excludes)) or {}
    assert {r['path'] for r in projection.get('files', [])} == before & after
    requests = disk_scope.additions(disk, sorted(roots), sorted(excludes))
    requested = set().union(*(included(r['roots'], r['excludes']) for r in requests))
    assert requested == after - before
    fresh = [(request, {'files': [{'path': p} for p in included(request['roots'], request['excludes'])]}) for request in requests]
    updated = disk_scope.extend(disk, sorted(roots), sorted(excludes), fresh)
    assert {r['path'] for r in updated['files']} == after


@given(st.sets(st.integers(0, 12)), st.sets(st.integers(0, 12)), st.sets(st.integers(0, 12)))
def test_empty_directory_candidates_never_include_scan_roots_or_retained_ancestors(existing, selected, retained):
    def path(i): return f'/data/dir{i % 3}/sub{i}/file'
    files = [{'path': path(i), 'kind': 'file'} for i in sorted(existing)]
    dirs = [{'path': p, 'kind': 'directory'} for p in sorted({'/data', *(f'/data/dir{i % 3}' for i in range(13)), *(f'/data/dir{i % 3}/sub{i}' for i in range(13))})]
    chosen = [f for f in files if f['path'] in {path(i) for i in selected}]
    refs = {path(i): {'keep'} for i in retained}
    actual = engine.emptied_directories(chosen, {'files': files, 'directories': dirs}, refs, set(), ['/data'])
    expected = {d['path'] for d in dirs if d['path'] != '/data'
                and any(contains(f['path'], d['path']) for f in chosen)
                and not any(contains(path(i), d['path']) for i in (existing - selected) | retained)}
    assert {d['path'] for d in actual} == expected
    assert actual == sorted(actual, key=lambda d: (-d['path'].count('/'), d['path']))
