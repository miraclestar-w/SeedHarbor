from qbclean.qb_labels import build_labels, tracker_evidence, task_labels
from qbclean.engine import analyze
from qbclean.models import Policy
from test_sites import paired
from test_engine import A, B


def test_station_purpose_and_title_labels_are_distinct():
    labels = task_labels({"tags": "站点/麒麟, 保种, IYUU自动辅种, 刷流-1234, 黑客帝国, PT", "category": "电影"})
    assert labels["sites"][0]["candidates"][0]["id"] == "ptd:hdkylin"
    assert set(labels["purposes"]) == {"保种", "IYUU自动辅种", "刷流-1234", "PT"}
    assert labels["title_hints"] == ["黑客帝国"]
    assert labels["category"] == "电影"


def test_same_tracker_multiple_labels_remain_evidence_and_keep_unknown():
    snapshot = paired()
    snapshot["trackers"] = [{"id": "one", "host": "unknown.example", "hashes": [A, B]}]
    snapshot["torrents"][0]["tags"] = "站点/麒麟, 站点/财神"
    snapshot["torrents"][1]["category"] = "站点/麒麟"
    view = analyze(snapshot, Policy())
    site = next(s for s in view["sites"] if s["id"] == "unknown.example")
    assert not site["recognized"]
    assert len(site["label_evidence"]) == 3
    assert all(row["total"] == 2 for row in site["label_evidence"])
    assert {row["source"] for row in site["label_evidence"]} == {"tag", "category"}
    assert not any(t["protected"] for t in view["tasks"])


def test_unknown_explicit_site_and_bare_alias_are_not_movie_hints():
    snapshot = {"torrents": [{"hash": A, "tags": "站点/我的小站, 我的小站"}],
                "qb_metadata": {"tags": ["未使用标签"], "categories": {"音乐": {}}, "synced_at": 123}}
    labels, summary = build_labels(snapshot)
    assert len(labels[A]["sites"]) == 2
    assert labels[A]["title_hints"] == []
    assert summary["synced_at"] == 123
    assert next(t for t in summary["tags"] if t["name"] == "未使用标签")["count"] == 0
    assert summary["categories"] == [{"name": "音乐", "count": 0}]


def test_evidence_is_deduplicated_per_task_and_scoped_to_host():
    snapshot = {"torrents": [{"hash": A, "tags": "站点/UBits, 站点/UBits"}, {"hash": B, "tags": "站点/麒麟"}]}
    labels, _ = build_labels(snapshot)
    evidence = tracker_evidence({"one": {A}, "two": {B}}, labels)
    assert evidence["one"][0]["count"] == 1
    assert evidence["one"][0]["candidates"][0]["id"] == "ptd:ubits"
    assert evidence["two"][0]["raw"] == "站点/麒麟"
