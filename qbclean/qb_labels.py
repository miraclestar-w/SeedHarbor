"""qB annotations as display metadata and reviewable station evidence."""
import collections
import re
from functools import lru_cache

from .sites import BY_ID

SITE_PREFIX = re.compile(r"^(?:站点|站名|site|tracker)[/／:：]\s*(.+)$", re.I)
PURPOSES = {"pt", "已整理", "未整理", "辅种", "保种", "刷流", "无效做种", "iyuu自动辅种", "iyuu", "moviepilot", "待整理", "下载中", "已完成"}
CONTENT_TYPES = {"电影", "电视", "电视剧", "音乐", "动漫", "动画", "纪录片", "综艺", "软件", "游戏", "其他", "movies", "tv", "music"}


def normalized(value):
    return re.sub(r"[\s_.\-]+", "", value.casefold())


NAMES = collections.defaultdict(set)


def reload_names():
    NAMES.clear()
    for key, site in BY_ID.items():
        for label in [site["id"], site["name"], *site.get("aka", [])]:
            if label:
                NAMES[normalized(label)].add(key)
    station_candidates.cache_clear()


@lru_cache(maxsize=4096)
def station_candidates(label):
    return tuple(sorted(NAMES.get(normalized(label), ())))


reload_names()


def split_tags(value):
    return sorted({s.strip() for s in (value.split(",") if isinstance(value, str) else value or []) if s.strip()})


def label_kind(raw, explicit_names=()):
    match = SITE_PREFIX.match(raw)
    label = match[1].strip() if match else raw
    low = raw.casefold()
    if not match and (low in PURPOSES or low.startswith(("刷流-", "iyuu", "用途/", "用途：", "用途:", "状态/"))):
        return "purpose", label, ()
    if not match and low in CONTENT_TYPES:
        return "other", label, ()
    ids = station_candidates(label)
    if match or ids or normalized(label) in explicit_names:
        return "site", label, ids
    return "other", label, ()


def task_labels(task, explicit_names=()):
    tags = split_tags(task.get("tags", ""))
    category = task.get("category", "")
    sites, purposes, titles, other = [], [], [], []
    for source, raw in [("tag", t) for t in tags] + ([("category", category)] if category else []):
        kind, label, ids = label_kind(raw, explicit_names)
        if kind == "site":
            sites.append({"raw": raw, "label": label, "source": source,
                          "candidates": [{"id": key, "name": BY_ID[key]["name"]} for key in ids]})
        elif kind == "purpose":
            purposes.append(raw)
        else:
            other.append(raw)
            if source == "tag" and re.search(r"[\u3400-\u9fff]", raw) and raw.casefold() not in CONTENT_TYPES and len(raw) <= 100:
                titles.append(raw)
    return {"tags": tags, "category": category, "sites": sites, "purposes": sorted(set(purposes)),
            "title_hints": sorted(set(titles)), "other": sorted(set(other))}


def build_labels(snapshot):
    explicit = {normalized(m[1].strip()) for t in snapshot["torrents"]
                for raw in [*split_tags(t.get("tags", "")), t.get("category", "")]
                if (m := SITE_PREFIX.match(raw))}
    tasks = {t["hash"]: task_labels(t, explicit) for t in snapshot["torrents"]}
    metadata = snapshot.get("qb_metadata", {})
    tags = collections.Counter(tag for t in tasks.values() for tag in t["tags"])
    categories = collections.Counter(t["category"] for t in tasks.values() if t["category"])
    for tag in metadata.get("tags", []):
        tags.setdefault(tag, 0)
    for category in metadata.get("categories", {}):
        categories.setdefault(category, 0)
    return tasks, {"synced_at": metadata.get("synced_at", snapshot.get("captured_at")),
                   "tags": [{"name": k, "count": v, "kind": label_kind(k, explicit)[0]} for k, v in sorted(tags.items(), key=lambda x: (-x[1], x[0]))],
                   "categories": [{"name": k, "count": v} for k, v in sorted(categories.items(), key=lambda x: (-x[1], x[0]))],
                   "tagged_tasks": sum(bool(t["tags"]) for t in tasks.values()),
                   "purpose_tasks": sum(bool(t["purposes"]) for t in tasks.values()),
                   "title_hint_tasks": sum(bool(t["title_hints"]) for t in tasks.values())}


def site_annotations(members):
    def counts(values):
        return [{"name": k, "count": n} for k, n in collections.Counter(values).most_common()]
    return {"tags": counts(x for t in members for x in t["qb_labels"]["tags"]),
            "categories": counts(t["category"] for t in members if t.get("category")),
            "purposes": counts(x for t in members for x in t["qb_labels"]["purposes"]),
            "site_labels": counts(x for t in members for x in {l["raw"] for l in t["qb_labels"]["sites"]})}


def tracker_evidence(host_tasks, labels):
    result = {}
    for host, hashes in host_tasks.items():
        groups = {}
        for h in hashes:
            for item in labels.get(h, {}).get("sites", []):
                key = (item["source"], item["raw"])
                row = groups.setdefault(key, {**item, "hashes": set()})
                row["hashes"].add(h)
        result[host] = [{**{k: v for k, v in row.items() if k != "hashes"}, "count": len(row["hashes"]),
                         "total": len(hashes), "host": host} for row in sorted(groups.values(), key=lambda r: (-len(r["hashes"]), r["raw"]))]
    return result


def infer_host_aliases(snapshot, existing_aliases, resolve_fn):
    """Auto-match unknown/ambiguous tracker hosts using unambiguous downloader site tags."""
    if not snapshot or not snapshot.get("torrents"):
        return {}
    labels, _ = build_labels(snapshot)
    host_tasks = collections.defaultdict(set)
    for tracker in snapshot.get("trackers", []):
        if tracker.get("host"):
            host_tasks[tracker["host"]].update(tracker.get("hashes", ()))
    for t in snapshot.get("torrents", []):
        if t.get("tracker_host") and not any(t["hash"] in hashes for hashes in host_tasks.values()):
            host_tasks[t["tracker_host"]].add(t["hash"])
    inferred = {}
    for host, hashes in host_tasks.items():
        if resolve_fn(host, existing_aliases)["match"] not in ("unknown", "ambiguous"):
            continue
        votes = collections.defaultdict(set)
        for h in hashes:
            for item in labels.get(h, {}).get("sites", []):
                candidates = item.get("candidates", [])
                if len(candidates) == 1:
                    votes[candidates[0]["id"]].add(h)
        if not votes:
            continue
        ranked = sorted(((site_id, len(matched)) for site_id, matched in votes.items()), key=lambda x: (-x[1], x[0]))
        top_id, top_count = ranked[0]
        total_votes = sum(count for _, count in ranked)
        if len(ranked) == 1 or (top_count > ranked[1][1] and top_count / total_votes >= 0.7):
            inferred[host] = top_id
    return inferred
