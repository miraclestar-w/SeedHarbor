import pytest

from qbclean.engine import analyze, site_storage
from qbclean.models import Policy, SiteRule, Thresholds
from qbclean.sites import automatic_match, migrate_policy, resolve_site
from test_engine import fixture_snapshot, A, B


def paired():
    snapshot = fixture_snapshot(False)
    snapshot["trackers"] = [
        {"id": "first", "host": "tracker.cspt.cc", "hashes": [A, B]},
        {"id": "second", "host": "tracker.cspt.top", "hashes": [A]},
    ]
    return snapshot


def test_exact_parent_legacy_rot13_and_www_domains():
    for host, site in [("tracker.m-team.cc", "mteam"), ("t.ubits.club", "ubits"),
                       ("tracker.chdbits.co", "chdbits"), ("tracker.hdkyl.in", "hdkylin")]:
        assert automatic_match(host)["id"] == "ptd:" + site
    assert automatic_match("TRACKER.M-TEAM.CC.")["name"] == "M-Team - TP"


def test_no_substring_guess_or_unlisted_sibling_domain():
    for host in ("tracker.m-team.cc.evil.net", "notubits.club", "tracker.unlisted-kame.example", "192.168.1.1"):
        assert automatic_match(host)["match"] == "unknown"


def test_manual_override_and_explicit_canonical_mapping():
    assert resolve_site("t.ubits.club", {"T.UBITS.CLUB.": "自定义站点"})["id"] == "alias:自定义站点"
    assert resolve_site("other.example", {"other.example": "ptd:ubits"})["id"] == "ptd:ubits"
    assert resolve_site("other.example", {"other.example": "UBits"})["id"] == "ptd:ubits"
    assert resolve_site("other.example", {"other.example": "alias:自定义站点"})["id"] == "alias:自定义站点"


def test_grouping_counts_tasks_once_but_keeps_tracker_addresses():
    result = analyze(paired(), Policy())
    assert len(result["sites"]) == 1
    site = result["sites"][0]
    assert (site["id"], site["name"], site["count"], site["tracker_count"]) == ("ptd:cspt", "财神", 2, 2)
    assert len(site["hosts"]) == 2
    assert result["tasks"][0]["sites"] == ["ptd:cspt"]


def test_legacy_rules_migrate_keep_wins_and_does_not_mutate_input():
    p = Policy(sites={"tracker.cspt.cc": SiteRule(mode="exit"), "tracker.cspt.top": SiteRule(mode="keep")})
    result = migrate_policy(p, paired())
    assert result.sites == {"ptd:cspt": SiteRule(mode="keep")}
    assert "tracker.cspt.cc" in p.sites
    assert all(t["protected"] for t in analyze(paired(), p)["tasks"])


def test_exit_does_not_expand_to_unconfigured_domain_after_merge():
    p = Policy(sites={"tracker.cspt.cc": SiteRule(mode="exit")})
    assert migrate_policy(p, paired()).sites["ptd:cspt"].mode == "rules"


def test_threshold_migration_uses_intersection():
    p = Policy(sites={"tracker.cspt.cc": SiteRule(thresholds=Thresholds(idle_days=90, ratio=.1, large_gib=80)),
                      "tracker.cspt.top": SiteRule(thresholds=Thresholds(idle_enabled=False, protect_days=60))})
    t = migrate_policy(p, paired()).sites["ptd:cspt"].thresholds
    assert (t.idle_days, t.ratio, t.large_gib, t.protect_days, t.idle_enabled) == (90, .1, 80, 60, False)


def test_canonical_keep_thresholds_survive_and_migration_is_idempotent():
    p = Policy(sites={"ptd:cspt": SiteRule(mode="keep", thresholds=Thresholds(idle_days=180))})
    one = migrate_policy(p, paired())
    assert one == p
    assert migrate_policy(one, paired()) == one


def test_manual_rename_and_split_preserve_protection():
    old = Policy(sites={"ptd:cspt": SiteRule(mode="keep")})
    new = old.model_copy(deep=True)
    new.aliases["tracker.cspt.cc"] = "其他站"
    result = migrate_policy(new, paired(), old)
    assert result.sites["alias:其他站"].mode == "keep"
    assert result.sites["ptd:cspt"].mode == "keep"


def test_manual_merge_with_existing_retained_site():
    s = paired()
    s["trackers"][1]["host"] = "unknown.example"
    old = Policy(sites={"ptd:cspt": SiteRule(mode="keep"), "unknown.example": SiteRule(mode="exit")})
    new = old.model_copy(deep=True)
    new.aliases["unknown.example"] = "ptd:cspt"
    result = migrate_policy(new, s, old)
    assert result.sites["ptd:cspt"].mode == "keep"
    assert "unknown.example" not in result.sites


def test_unknown_same_task_is_only_a_suggestion():
    s = paired()
    s["trackers"][1]["host"] = "unknown.example"
    result = analyze(s, Policy())
    site = next(s for s in result["sites"] if s["id"] == "unknown.example")
    assert not site["recognized"]
    assert site["suggestions"] == [{"id": "ptd:cspt", "name": "财神", "overlap": 1}]
    assert len(result["sites"]) == 2


def test_file_occupancy_deduplicates_cross_seeds_and_hardlinks():
    f = {"path": "/data/film", "kind": "file", "size": 1000, "allocated": 4096, "dev": 1, "ino": 1, "refs": [A, B]}
    hardlink = {**f, "path": "/data/second", "refs": [A]}
    own = {**f, "path": "/data/only", "ino": 2, "refs": [A]}
    result = site_storage([f, hardlink, own], {A: ["one"], B: ["two"]})
    assert result["one"] == {"allocated": 8192, "shared": 4096, "exclusive": 4096, "files": 2}
    assert result["two"] == {"allocated": 4096, "shared": 4096, "exclusive": 0, "files": 1}


def test_same_station_multiple_tasks_do_not_count_as_cross_site_shared():
    s = paired()
    result = analyze(s, Policy())
    assert result["sites"][0]["storage"]["shared"] == 0
    assert result["sites"][0]["storage"]["allocated"] == 8192


def test_preferred_resource_sites_follow_alias_split_without_losing_protection():
    from test_engine import fixture_snapshot
    from qbclean.models import Policy
    from qbclean.sites import migrate_policy
    previous=Policy(aliases={'a.pt':'同站','b.pt':'同站'},resource_keep_sites=['alias:同站'])
    changed=previous.model_copy(deep=True)
    changed.aliases={'a.pt':'甲站','b.pt':'乙站'}
    result=migrate_policy(changed,fixture_snapshot(),previous)
    assert set(result.resource_keep_sites)=={'alias:甲站','alias:乙站'}


@pytest.mark.parametrize('bad', [None, 123, {}, 'javascript:alert(1)', 'https://[broken/',
    'https://demo.invalid:99999/', 'https://user:password@demo.invalid/',
    'https://demo.invalid/?token=secret', 'https://demo.invalid/#secret',
    'https://demo.invalid/\npath', 'https://demo.invalid\\@other.invalid/'])
def test_homepage_ignores_unsafe_or_malformed_urls_and_uses_next_valid_entry(monkeypatch, bad):
    from qbclean import sites
    monkeypatch.setitem(sites.BY_ID, 'custom:test', {'urls': [bad, 'https://demo.invalid/']})
    assert sites.site_homepage('custom:test') == 'https://demo.invalid/'


def test_homepage_accepts_http_but_never_uses_tracker_urls_or_guessed_aliases(monkeypatch):
    from qbclean import sites
    monkeypatch.setitem(sites.BY_ID, 'custom:test', {'urls': ['http://demo.invalid:8080/']})
    assert sites.site_homepage('custom:test') == 'http://demo.invalid:8080/'
    monkeypatch.setitem(sites.BY_ID, 'custom:test', {'urls': 'https://demo.invalid/'})
    assert sites.site_homepage('custom:test') == ''
    monkeypatch.setitem(sites.BY_ID, 'custom:test', {'trackerUrls': ['https://tracker.invalid/announce']})
    assert sites.site_homepage('custom:test') == ''
    assert sites.site_homepage('alias:demo') == ''
