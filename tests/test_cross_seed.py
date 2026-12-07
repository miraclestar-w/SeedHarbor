import pytest
from qbclean.engine import analyze, make_plan, prepare_structure
from qbclean.models import Policy, Selection, SiteRule
from test_engine import A, B, fixture_snapshot, regular_references


def test_shared_files_across_sites_create_one_group_with_two_task_rows():
    view = analyze(fixture_snapshot(), Policy())
    group, = view['cross_seed']['groups']
    assert group['hashes'] == [A, B]
    assert group['sites'] == ['a.pt', 'b.pt']
    assert group['allocated'] == 4096
    assert group['kind'] == 'shared_files'
    assert group['sharing'] == 'full'
    assert group['file_layouts'] == group['unique_files'] == group['shared_files'] == 1
    assert all(t['cross_group'] == group['id'] for t in view['tasks'])
    assert all(not t['eligible'] for t in view['tasks'])  # switch still applies


def test_same_name_and_directory_with_distinct_files_are_not_cross_seeds():
    snapshot = fixture_snapshot(False)
    for t in snapshot['torrents']:
        t.update(name='same movie', content_path='/data/same_directory')
    view = analyze(snapshot, Policy())
    assert view['cross_seed']['groups'] == []


def test_two_domains_mapped_to_same_station_do_not_count_as_two_sites():
    snapshot = fixture_snapshot()
    structure = prepare_structure(snapshot, Policy())
    assert len(analyze(snapshot, Policy(), structure=structure)['cross_seed']['groups']) == 1
    policy = Policy(aliases={'a.pt': '同站', 'b.pt': '同站'})
    assert analyze(snapshot, policy, structure=structure)['cross_seed']['groups'] == []


def test_one_task_with_multiple_station_trackers_is_explicitly_distinguished():
    snapshot = fixture_snapshot(False)
    snapshot['trackers'][1]['hashes'].append(A)
    group, = analyze(snapshot, Policy())['cross_seed']['groups']
    assert group['hashes'] == [A]
    assert group['kind'] == 'multi_tracker'
    assert group['sharing'] == 'single'


def test_hardlink_groups_use_disk_identity_but_never_claim_freed_retained_bytes():
    snapshot = fixture_snapshot(False)
    for f in snapshot['disk']['files'][:2]:
        f.update(ino=10, nlink=2)
    view = analyze(snapshot, Policy(include_cross_seed=True))
    group, = view['cross_seed']['groups']
    assert group['hashes'] == [A, B] and group['allocated'] == 4096
    assert group['sharing'] == 'full' and group['unique_files'] == 1
    plan = make_plan(snapshot, Policy(include_cross_seed=True), Selection(hashes=[A], delete_task_files=True), reference_resolver=regular_references)
    assert [f['path'] for f in plan['files']] == ['/data/a.mkv']
    assert plan['stats']['estimated_reclaim'] == 0


def test_partial_overlap_forms_connected_group_and_keeps_retained_paths():
    snapshot = fixture_snapshot()
    c = 'c' * 40
    snapshot['torrents'].append({**snapshot['torrents'][0], 'hash': c, 'name': 'third'})
    snapshot['files'][B].append({'name': 'second.mkv', 'size': 100})
    snapshot['files'][c] = [{'name': 'second.mkv', 'size': 100}]
    snapshot['trackers'].append({'id': 'third', 'host': 'c.pt', 'hashes': [c]})
    snapshot['disk']['files'].append({**snapshot['disk']['files'][0], 'path': '/data/second.mkv', 'ino': 99})
    policy = Policy(include_cross_seed=True, sites={'c.pt': SiteRule(mode='keep')})
    group, = analyze(snapshot, policy)['cross_seed']['groups']
    assert group['task_count'] == 3
    assert group['sharing'] == 'partial' and group['file_layouts'] == 3
    assert group['shared_files'] == 2 and group['common_files'] == 0
    assert group['member_file_counts'] == {A:1, B:2, c:1}
    plan = make_plan(snapshot, policy, Selection(hashes=[A, B], delete_task_files=True), reference_resolver=regular_references)
    assert [f['path'] for f in plan['files']] == ['/data/movie.mkv']
    assert plan['protected_files'] == [{'path': '/data/second.mkv', 'retained_by': [c]}]


def test_incomplete_detail_inventory_never_claims_confirmed_cross_seed_groups():
    snapshot = fixture_snapshot()
    del snapshot['files'][B]
    view = analyze(snapshot, Policy())
    assert view['cross_seed']['groups'] == []
    assert view['cross_seed']['complete'] is False


def test_task_only_and_all_references_file_delete_remain_separate_choices():
    snapshot = fixture_snapshot()
    policy = Policy(include_cross_seed=True)
    tasks_only = make_plan(snapshot, policy, Selection(hashes=[A, B]))
    files_too = make_plan(snapshot, policy, Selection(hashes=[A, B], delete_task_files=True), reference_resolver=regular_references)
    assert tasks_only['files'] == []
    assert len(files_too['files']) == 1
    assert files_too['stats']['estimated_reclaim'] == 4096


def test_resource_list_includes_single_site_tasks_and_groups_cross_seed_only_once():
    snapshot = fixture_snapshot()
    c = 'c' * 40
    snapshot['torrents'].append({**snapshot['torrents'][0], 'hash': c})
    snapshot['files'][c] = [{'name': 'only-c.mkv', 'size': 100}]
    snapshot['trackers'].append({'id': 'third', 'host': 'c.pt', 'hashes': [c]})
    groups = analyze(snapshot, Policy())['cross_seed']['resources']
    assert len(groups) == 2
    assert sorted(g['task_count'] for g in groups) == [1, 2]
    assert all(g['eligible'] for g in groups)  # whole-resource selection is explicit


def test_resource_plan_removes_all_tasks_and_files_but_wanted_site_blocks_whole_group():
    import pytest
    snapshot = fixture_snapshot()
    group, = analyze(snapshot, Policy())['cross_seed']['resources']
    chosen = Selection(resource_ids=[group['id']], delete_task_files=True)
    plan = make_plan(snapshot, Policy(), chosen)
    assert plan['hashes'] == [A, B] and len(plan['files']) == 1
    chosen.keep_sites = ['a.pt']
    with pytest.raises(ValueError, match='保留的站点'):
        make_plan(snapshot, Policy(), chosen)


def test_protected_member_blocks_resource_deletion_and_changed_group_id_requires_review():
    import pytest
    snapshot = fixture_snapshot()
    policy = Policy(sites={'b.pt': SiteRule(mode='keep')})
    group, = analyze(snapshot, policy)['cross_seed']['resources']
    assert not group['eligible']
    with pytest.raises(ValueError, match='完全保留'):
        make_plan(snapshot, policy, Selection(resource_ids=[group['id']]))
    with pytest.raises(ValueError, match='共用关系已变化'):
        make_plan(snapshot, Policy(), Selection(resource_ids=['old-group']))


def test_same_path_conflicting_sizes_is_unknown_not_full_sharing():
    snapshot = fixture_snapshot()
    snapshot['files'][B][0]['size'] += 1
    group, = analyze(snapshot, Policy())['cross_seed']['resources']
    assert group['sharing'] == 'unknown'


def test_generated_temporary_alias_is_not_evidence_of_full_sharing():
    snapshot = fixture_snapshot()
    snapshot['files'][B][0]['name'] += '.!qB'
    groups = analyze(snapshot, Policy())['cross_seed']['resources']
    assert len(groups) == 2 and all(g['task_count'] == 1 for g in groups)


def test_partial_sets_compare_mapped_paths_without_reading_disk():
    snapshot = fixture_snapshot()
    snapshot['disk'] = None
    snapshot['torrents'][1]['save_path'] = '/container'
    policy = Policy(path_maps=[{'from':'/container', 'to':'/data'}])
    group, = analyze(snapshot, policy)['cross_seed']['resources']
    assert group['sharing'] == 'full' and group['allocated'] is None
    snapshot['files'][B].append({'name':'extra.txt', 'size':0})
    group, = analyze(snapshot, policy)['cross_seed']['resources']
    assert group['sharing'] == 'partial' and group['unique_files'] == 2


def test_excluded_task_with_zero_measured_bytes_is_not_known_empty():
    snapshot = fixture_snapshot()
    for t in snapshot['torrents']:
        t['save_path'] = '/music'
    snapshot['disk']['roots'] = ['/data']
    policy = Policy(exclude_paths=['/music'])
    view = analyze(snapshot, policy)
    group, = view['cross_seed']['resources']
    assert group['allocated'] == 0
    assert group['storage_coverage'] == {'covered': 0, 'unmeasured': 2, 'reasons': ['excluded']}
    assert all(s['storage_coverage']['unmeasured'] == 1 for s in view['sites'])
    with pytest.raises(ValueError, match='目录未统计'):
        make_plan(snapshot, policy, Selection(resource_ids=[group['id']], delete_task_files=True))


def test_outside_scope_and_unreadable_paths_are_not_confirmed_zero():
    for location, disk_field, reason in [('/elsewhere', 'roots', 'outside'), ('/data', 'errors', 'unreadable'), ('/data', 'skipped', 'unreadable')]:
        snapshot = fixture_snapshot()
        for t in snapshot['torrents']:
            t['save_path'] = location
        snapshot['disk']['files'] = []
        snapshot['disk'][disk_field] = ([{'path': '/data', 'reason': 'PermissionError'}] if disk_field == 'errors' else ['/data'])
        group, = analyze(snapshot, Policy())['cross_seed']['resources']
        assert group['allocated'] == 0
        assert group['storage_coverage']['unmeasured'] == 2
        assert group['storage_coverage']['reasons'] == [reason]


def test_missing_files_in_successful_scan_are_measured_zero():
    snapshot = fixture_snapshot()
    snapshot['disk']['files'] = []
    snapshot['disk']['roots'] = ['/data']
    group, = analyze(snapshot, Policy())['cross_seed']['resources']
    assert group['allocated'] == 0
    assert group['storage_coverage'] == {'covered': 2, 'unmeasured': 0, 'reasons': []}


def test_partly_excluded_group_preserves_measured_bytes_and_marks_incomplete_total():
    snapshot = fixture_snapshot()
    snapshot['files'][A].append({'name': 'excluded/other.mkv', 'size': 100})
    view = analyze(snapshot, Policy(exclude_paths=['/data/excluded']))
    group, = view['cross_seed']['resources']
    assert group['allocated'] == 4096
    assert group['storage_coverage'] == {'covered': 2, 'unmeasured': 1, 'reasons': ['excluded']}
    assert next(s for s in view['sites'] if s['id'] == 'a.pt')['storage_coverage']['unmeasured'] == 1
    assert next(s for s in view['sites'] if s['id'] == 'b.pt')['storage_coverage']['unmeasured'] == 0
