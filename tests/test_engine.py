import copy
import time
import pytest

from qbclean.engine import analyze, file_refs, make_plan, storage_estimate
from qbclean.models import Policy, Selection, SiteRule

def regular_references(paths):
    return [{'path': p, 'status': 'file', 'target': p} for p in paths]


A, B = "a" * 40, "b" * 40


def fixture_snapshot(shared=True):
    now = time.time()
    tasks = [{"hash": h, "name": "film " + h[0], "save_path": "/data", "content_path": "/data/movie.mkv" if shared else "/data/" + h[0] + ".mkv",
              "state": "stalledUP", "progress": 1, "size": 100 * 1024**3,
              "uploaded": 100, "ratio": .01, "seeding_time": 100 * 86400,
              "last_activity": now - 90 * 86400, "added_on": now - 150 * 86400, "completion_on": now - 140 * 86400}
             for h in (A, B)]
    files = {h: [{"name": "movie.mkv" if shared else h[0] + ".mkv", "size": 100}] for h in (A, B)}
    disk = [{"path": "/data/" + name, "size": 100, "allocated": 4096, "dev": 1, "ino": i, "nlink": 1,
             "mtime_ns": 10, "ctime_ns": 10, "mode": 33188, "kind": "file"} for i, name in enumerate(["movie.mkv", "orphan.bin"] if shared else ["a.mkv", "b.mkv", "orphan.bin"], 1)]
    return {"captured_at": now, "version": "test", "torrents": tasks,
            "trackers": [{"id": "one", "host": "a.pt", "hashes": [A]}, {"id": "two", "host": "b.pt", "hashes": [B]}],
            "files": files, "files_complete": True, "details": {}, "disk": {"files": disk, "errors": []}}


def test_remove_one_cross_seed_never_deletes_shared_data():
    s = fixture_snapshot()
    p = Policy(include_cross_seed=True, sites={"b.pt": SiteRule(mode="keep")})
    plan = make_plan(s, p, Selection(hashes=[A], delete_task_files=True))
    assert plan["files"] == []
    assert plan["protected_files"] == [{"path": "/data/movie.mkv", "retained_by": [B]}]
    assert plan["stats"]["estimated_reclaim"] == 0


def test_select_all_references_counts_data_once():
    plan = make_plan(fixture_snapshot(), Policy(include_cross_seed=True), Selection(hashes=[A, B], delete_task_files=True))
    assert len(plan["files"]) == 1
    assert plan["stats"]["estimated_reclaim"] == 4096


def test_partial_overlap_only_deletes_unshared_file():
    s = fixture_snapshot()
    s["files"][A].append({"name": "unique.txt", "size": 2})
    s["disk"]["files"].append({**s["disk"]["files"][1], "path": "/data/unique.txt", "ino": 9})
    p = make_plan(s, Policy(include_cross_seed=True), Selection(hashes=[A], delete_task_files=True), reference_resolver=regular_references)
    assert [f["path"] for f in p["files"]] == ["/data/unique.txt"]


def test_cross_seed_switch_excludes_tasks_but_keeps_references():
    s = fixture_snapshot()
    result = analyze(s, Policy())
    assert all(t["shared"] and not t["eligible"] for t in result["tasks"])
    assert not next(f for f in result["disk_files"] if f["path"] == "/data/movie.mkv")["orphan"]
    with pytest.raises(ValueError):
        make_plan(s, Policy(), Selection(hashes=[A]))


def test_keep_station_overrides_other_site_exit():
    s = fixture_snapshot(False)
    s["trackers"][1]["hashes"].append(A)
    policy = Policy(sites={"a.pt": SiteRule(mode="exit"), "b.pt": SiteRule(mode="keep")})
    row = analyze(s, policy)["tasks"][0]
    assert row["protected"] and not row["eligible"] and "exit" not in row["groups"]


@pytest.mark.parametrize('basis', ['added_on', 'completion_on'])
def test_protection_reason_explains_site_rule_age_and_remaining_days(basis):
    s = fixture_snapshot(False)
    s['torrents'][0][basis] = s['captured_at'] - 8 * 86400
    task = analyze(s, Policy())['tasks'][0]
    assert task['protection']['days'] == 30
    assert task['protection']['remaining_days'] == 22
    reason = '；'.join(task['reasons'])
    assert 'a.pt：本工具设置了 30 天' in reason and '还剩 22.0 天' in reason
    assert ('加入下载器' if basis == 'added_on' else '下载完成') in reason
    assert '缺少任务时间' not in reason and not task['resource_eligible']


def test_missing_time_is_distinct_and_zero_days_disables_age_protection():
    from qbclean.models import Thresholds
    s = fixture_snapshot(False)
    s['torrents'][0].update(added_on=0, completion_on=0)
    task = analyze(s, Policy())['tasks'][0]
    assert '未提供加入时间和完成时间' in '；'.join(task['reasons'])
    assert task['protection']['remaining_days'] is None
    zero = analyze(s, Policy(defaults=Thresholds(protect_days=0)))['tasks'][0]
    assert zero['resource_eligible'] and zero['protection'] is None


def test_each_station_protection_reason_uses_its_own_threshold():
    from qbclean.models import Thresholds
    s = fixture_snapshot(False)
    s['trackers'][1]['hashes'].append(A)
    s['torrents'][0]['completion_on'] = s['captured_at'] - 2 * 86400
    task = analyze(s, Policy(sites={'a.pt': SiteRule(thresholds=Thresholds(protect_days=7))}))['tasks'][0]
    reason = '；'.join(task['reasons'])
    assert 'a.pt：本工具设置了 7 天' in reason and '还剩 5.0 天' in reason
    assert 'b.pt：本工具设置了 30 天' in reason and '还剩 28.0 天' in reason


def test_incomplete_inventory_blocks_even_task_only_plan():
    s = fixture_snapshot()
    del s["files"][B]
    with pytest.raises(ValueError, match="引用"):
        make_plan(s, Policy(include_cross_seed=True), Selection(hashes=[A]))


def test_unknown_activity_does_not_qualify_idle():
    s = fixture_snapshot(False)
    s["torrents"][0]["last_activity"] = 0
    assert "idle" not in analyze(s, Policy())["tasks"][0]["groups"]


def test_three_low_efficiency_groups_overlap():
    row = analyze(fixture_snapshot(False), Policy())["tasks"][0]
    assert set(row["groups"]) == {"idle", "cumulative", "large"}


def test_disk_errors_block_file_deletion():
    s = fixture_snapshot(False)
    s["disk"]["errors"] = [{"path": "/data", "reason": "permission"}]
    with pytest.raises(ValueError, match="磁盘"):
        make_plan(s, Policy(), Selection(orphan_paths=["/data/orphan.bin"]))


def test_path_traversal_causes_incomplete_references():
    s = fixture_snapshot()
    s["files"][A][0]["name"] = "../important.txt"
    _, errors = file_refs(s, Policy())
    assert A in errors


def test_task_only_does_not_require_ssh_disk_scan():
    s = fixture_snapshot(False)
    s["disk"] = None
    p = make_plan(s, Policy(), Selection(hashes=[A]))
    assert p["files"] == []


def test_torrent_file_matches_infohash_not_filename():
    s = fixture_snapshot()
    f = s["disk"]["files"][1]
    f.update(path="/data/renamed.torrent", torrent_hash_v1=B)
    row = next(f for f in analyze(s, Policy())["disk_files"] if f["type"] == "torrent")
    assert row["refs"] == [B] and not row["orphan"]


def test_hardlink_space_not_falsely_freed():
    f = {"path": "/one", "size": 100, "allocated": 4096, "ino": 1, "dev": 1, "nlink": 2}
    assert storage_estimate([f])["estimated_reclaim"] == 0
    assert storage_estimate([f, {**f, "path": "/two"}])["estimated_reclaim"] == 4096


def test_tracker_first_failure_not_marked_persistent():
    s = fixture_snapshot(False)
    s["details"] = {A: [{"host": "a.pt", "status": 4, "message": "timed out"}]}
    a = analyze(s, Policy())["tasks"][0]["anomalies"][0]
    assert a["type"] == "tracker"


def test_missing_files_is_report_not_immediate_delete():
    s = fixture_snapshot(False)
    s["torrents"][0]["state"] = "missingFiles"
    assert analyze(s, Policy())["tasks"][0]["anomalies"][0]["type"] == "missing"


def test_new_task_and_active_download_protected():
    s = fixture_snapshot(False)
    s["torrents"][0].update(added_on=time.time(), completion_on=time.time())
    s["torrents"][1].update(progress=.9, state="downloading")
    assert all(not t["eligible"] for t in analyze(s, Policy())["tasks"])


def test_retained_torrent_symlink_blocks_orphan_target_delete():
    s = fixture_snapshot(False)
    s["disk"]["files"][1]["kind"] = "link"
    with pytest.raises(ValueError, match="SSH"):
        make_plan(s, Policy(), Selection(orphan_paths=["/data/orphan.bin"]))


def test_site_upload_excludes_other_sites_cross_seed_tasks_but_resource_sums_them():
    snapshot = fixture_snapshot()
    snapshot['torrents'][0]['uploaded'] = 100
    snapshot['torrents'][1]['uploaded'] = 500
    result = analyze(snapshot, Policy())
    assert {s['id']: s['uploaded'] for s in result['sites']} == {'a.pt': 100, 'b.pt': 500}
    assert result['cross_seed']['resources'][0]['uploaded'] == 600
