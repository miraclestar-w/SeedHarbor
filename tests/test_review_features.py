import copy
import time
import pytest
from qbclean.engine import analyze, make_plan, preflight_tasks
from qbclean.models import Policy, Selection, SiteRule
from test_engine import A, B, fixture_snapshot, regular_references


def test_override_is_explicit_and_does_not_change_rules_or_shared_file_protection():
    s = fixture_snapshot()
    policy = Policy(sites={'a.pt': SiteRule(mode='keep'), 'b.pt': SiteRule(mode='keep')})
    original = policy.model_dump()
    with pytest.raises(ValueError):
        make_plan(s, policy, Selection(hashes=[A], delete_task_files=True), reference_resolver=regular_references)
    plan = make_plan(s, policy, Selection(hashes=[A], delete_task_files=True, allow_protected=True))
    assert plan['files'] == [] and plan['protected_files'][0]['retained_by'] == [B]
    assert plan['overridden_tasks'][0]['hash'] == A
    assert policy.model_dump() == original


def test_new_protected_resource_can_be_previewed_but_busy_task_cannot():
    s = fixture_snapshot()
    s['torrents'][0]['added_on'] = time.time()
    g, = analyze(s, Policy())['cross_seed']['resources']
    assert g['selectable'] and not g['eligible']
    plan = make_plan(s, Policy(), Selection(resource_ids=[g['id']], allow_protected=True))
    assert [t['hash'] for t in plan['overridden_tasks']] == [A]
    s['torrents'][0]['state'] = 'checkingUP'
    with pytest.raises(ValueError):
        make_plan(s, Policy(), Selection(resource_ids=[g['id']], allow_protected=True))


def test_override_cannot_bypass_wanted_station_resource_filter():
    s = fixture_snapshot()
    g, = analyze(s, Policy())['cross_seed']['resources']
    with pytest.raises(ValueError, match='保留的站点'):
        make_plan(s, Policy(), Selection(resource_ids=[g['id']], keep_sites=['a.pt'], allow_protected=True))


def test_resource_reclaim_counts_all_link_paths_but_excludes_external_links():
    s = fixture_snapshot(False)
    for f in s['disk']['files'][:2]:
        f.update(ino=44, nlink=3)
    g, = analyze(s, Policy())['cross_seed']['resources']
    assert g['allocated'] == 4096 and g['logical_deleted'] == 200
    assert g['estimated_reclaim'] == 0 and g['retained_by_hardlinks'] == 4096
    for f in s['disk']['files'][:2]: f['nlink'] = 2
    g, = analyze(s, Policy())['cross_seed']['resources']
    assert g['estimated_reclaim'] == 4096 and g['retained_by_hardlinks'] == 0
    plan = make_plan(s, Policy(), Selection(resource_ids=[g['id']], delete_task_files=True))
    assert plan['stats']['estimated_reclaim'] == g['estimated_reclaim']


def test_no_disk_never_claims_reclaim_estimate():
    s = fixture_snapshot();s['disk'] = None
    g, = analyze(s, Policy())['cross_seed']['resources']
    assert g['allocated'] is None and g['estimated_reclaim'] is None


def test_preflight_only_current_tasks_in_possible_reference_roots():
    s = fixture_snapshot(False)
    c = 'c' * 40
    s['torrents'].append({**s['torrents'][1], 'hash': c, 'save_path': '/other', 'content_path': '/other/c.mkv'})
    s['files'][c] = [{'name': 'c.mkv'}]
    plan = make_plan(s, Policy(), Selection(hashes=[A], delete_task_files=True), reference_resolver=regular_references)
    assert {t['hash'] for t in preflight_tasks(s, Policy(), plan)} == {A, B}
    assert preflight_tasks(s, Policy(), {**plan, 'files': []}) == []
    s['disk']['skipped'] = ['/other']
    assert {t['hash'] for t in preflight_tasks(s, Policy(), plan)} == {A, B, c}


def test_preflight_includes_download_paths_and_path_mappings():
    s = fixture_snapshot(False)
    s['torrents'][1].update(save_path='/other', download_path='/container')
    p = Policy(path_maps=[{'from': '/container', 'to': '/data'}])
    plan = make_plan(s, p, Selection(hashes=[A], delete_task_files=True), reference_resolver=regular_references)
    assert {t['hash'] for t in preflight_tasks(s, p, plan)} == {A, B}
