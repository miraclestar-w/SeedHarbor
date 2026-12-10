import collections
import hashlib
import json
import posixpath
import time

from .qb_labels import build_labels, site_annotations, tracker_evidence
from .bonus import analyze_site_bonus
from .cross_seed import reference_groups, multi_site_groups, resource_groups
from .models import SiteRule
from .storage import allocations, file_key
from .releases import task_clues, resolve_clues
from .sites import BY_ID, CATALOG, migrate_policy, observed_hosts, resolve_site, site_homepage, site_icon
from .paths import normalize as norm, within as under, is_root, relative, mapped as map_path, PathIndex

GIB = 1024 ** 3
DAY = 86400


def mapped(path, policy):
    return map_path(path, policy.path_maps)


def file_refs(snapshot, policy, inventory=None, *, evidence=False, path_cache=None):
    """Safety refs include possible temporary paths; display refs require evidence."""
    refs = collections.defaultdict(set)
    path_cache = {} if path_cache is None else path_cache
    present = {f['path'] for f in (snapshot.get('disk') or {}).get('files', []) if f.get('kind') == 'file'} if evidence else set()
    errors = []
    for t in snapshot["torrents"]:
        h = t["hash"]
        files = snapshot.get("files", {}).get(h)
        if not files:
            errors.append(h)
            continue
        for f in files:
            try:
                name = f["name"]
                bases = {t["save_path"]}
                if t.get("download_path"):
                    bases.add(t["download_path"])
                for base in bases:
                    if not isinstance(base, str) or not isinstance(name, str):
                        raise ValueError('非法保存路径或文件名')
                    key = (base, name, t.get('client_id') == 'transmission')
                    candidates = path_cache.get(key)
                    if candidates is None:
                        safe_name = relative(name, base)
                        path = mapped(base.rstrip('/\\') + '/' + safe_name, policy)
                        candidates = ((path, path + '.part') if key[2] else
                                      (path, path + '.!qB', posixpath.join(posixpath.dirname(path), '.unwanted', posixpath.basename(path))))
                        if len(path_cache) < 65536:
                            path_cache[key] = candidates
                    path, *variants = candidates
                    actual = evidence and any(p in present for p in candidates)
                    if not evidence or actual or base == t['save_path']:
                        if not evidence or path in present or not actual:
                            refs[path].add(h)
                            if inventory is not None:
                                inventory[h].add((path, f.get('size')))
                        for alias in variants:
                            if not evidence or alias in present:
                                refs[alias].add(h)
                                if evidence and inventory is not None and alias in present:
                                    inventory[h].add((alias, f.get('size')))
            except (KeyError, ValueError, TypeError):
                errors.append(h)
    return dict(refs), sorted(set(errors))


def discovered_roots(snapshot, policy):
    paths = {t[field] for t in snapshot['torrents'] for field in ('save_path', 'download_path') if t.get(field)}
    return sorted({mapped(path, policy) for path in paths})


def root_paths(snapshot, policy):
    paths = set(discovered_roots(snapshot, policy) if policy.scan_roots is None else policy.scan_roots)
    paths.update(policy.extra_roots)
    paths = {norm(p) for p in paths if p.strip()}
    excluded = [norm(p) for p in policy.exclude_paths]
    paths = {p for p in paths if not any(under(p, e) for e in excluded)}
    if any(is_root(p) for p in paths):
        raise ValueError("不允许扫描整个根目录，请选择具体下载目录")
    roots = []
    for path in sorted(paths, key=len):
        if not any(under(path, r) for r in roots):
            roots.append(path)
    return sorted(roots)


def task_sites(snapshot, policy):
    sites = collections.defaultdict(set)
    for tracker in snapshot.get("trackers", []):
        station = resolve_site(tracker["host"], policy.aliases)["id"]
        for h in tracker["hashes"]:
            sites[h].add(station)
    for t in snapshot["torrents"]:
        if not sites[t["hash"]]:
            host = t.get("tracker_host") or "未识别站点"
            sites[t["hash"]].add(resolve_site(host, policy.aliases)["id"])
    return {h: sorted(ss) for h, ss in sites.items()}


def safe_state(t):
    state = t.get("state", "").lower()
    return (t.get("progress", 0) >= 1 or state == "missingfiles") and not any(
        x in state for x in ("checking", "moving", "meta", "allocating"))


def storage_coverage(snapshot, policy, inventory):
    """Distinguish an unmeasured reference from a measured zero; metadata only."""
    disk = snapshot.get('disk')
    roots = disk['roots'] if disk and 'roots' in disk else root_paths(snapshot, policy)
    excluded = set(policy.exclude_paths) | set((disk or {}).get('excludes', []))
    excluded.update(mapped(p, policy) for p in snapshot.get('protected_paths', []))
    unreadable = [(e.get('path') or '/') for e in (disk or {}).get('errors', [])]
    unreadable.extend((disk or {}).get('skipped', []))
    root_index, excluded_index, unreadable_index = PathIndex(roots), PathIndex(excluded), PathIndex(unreadable)
    cache, result = {}, {}
    for task in snapshot['torrents']:
        paths = {path for path, _ in inventory.get(task['hash'], ())}
        reasons, covered, unmeasured = set(), 0, 0
        if not paths:
            reasons.add('details')
            unmeasured = 1
        for path in paths:
            if path not in cache:
                cache[path] = ('unscanned' if not disk else
                               'excluded' if excluded_index.covers(path) else
                               'outside' if not root_index.covers(path) else
                               'unreadable' if unreadable_index.covers(path) else '')
            reason = cache[path]
            if reason:
                reasons.add(reason)
                unmeasured += 1
            else:
                covered += 1
        result[task['hash']] = {'covered': covered, 'unmeasured': unmeasured, 'reasons': sorted(reasons)}
    return result


def combined_coverage(hashes, coverage):
    values = [coverage[h] for h in hashes]
    return {'covered': sum(v['covered'] for v in values),
            'unmeasured': sum(v['unmeasured'] for v in values),
            'reasons': sorted({r for v in values for r in v['reasons']})}


def prepare_structure(snapshot, policy):
    """Display cache only; deletion plans always rebuild their references."""
    inventory = collections.defaultdict(set)
    # Reuse path expansion only inside this snapshot/policy calculation. A new
    # preview or execution always rebuilds references from its own current data.
    path_cache = {}
    refs, ref_errors = file_refs(snapshot, policy, path_cache=path_cache)
    display_refs, _ = file_refs(snapshot, policy, inventory, evidence=True, path_cache=path_cache)
    shared = set()
    for hashes in display_refs.values():
        if len(hashes) > 1:
            shared.update(hashes)
    content_groups = collections.defaultdict(list)
    for t in snapshot["torrents"]:
        if t.get("content_path"):
            content_groups[t["content_path"]].append(t["hash"])
    for hashes in content_groups.values():
        if len(hashes) > 1:
            shared.update(hashes)
    disk = snapshot.get("disk")
    disk_rows = []
    if disk:
        active_infohashes = collections.defaultdict(set)
        for t in snapshot["torrents"]:
            for key in ("hash", "infohash_v1", "infohash_v2"):
                if t.get(key):
                    active_infohashes[t[key].lower()].add(t["hash"])
        for f in disk.get("files", []):
            used = set(refs.get(f["path"], []))
            for key in ("torrent_hash_v1", "torrent_hash_v2"):
                if f.get(key) in active_infohashes:
                    used.update(active_infohashes[f[key]])
            used = sorted(used)
            disk_rows.append({**f, "refs": used, "orphan": not used and f.get("kind") == "file",
                              "type": "torrent" if f["path"].endswith(".torrent") else "data"})
    labels, label_summary = build_labels(snapshot)
    cross_references = reference_groups(snapshot, display_refs, disk_rows, inventory)
    shared.update(h for g in cross_references["groups"] if len(g["hashes"]) > 1 for h in g["hashes"])
    return {"shared": shared, "ref_errors": ref_errors, "disk_rows": disk_rows, "safety_refs": refs,
            "release_clues": {t['hash']: task_clues(t, snapshot.get('files', {}).get(t['hash'], [])) for t in snapshot['torrents']},
            "roots": root_paths(snapshot, policy), "labels": labels, "label_summary": label_summary,
            "storage_coverage": storage_coverage(snapshot, policy, inventory),
            "cross_references": cross_references}


def analyze(snapshot, policy, observations=None, structure=None, release_mappings=None, bonus_rules=None):
    policy = migrate_policy(policy, snapshot)
    now = snapshot.get("captured_at", time.time())
    sites = task_sites(snapshot, policy)
    host_matches = {h: resolve_site(h, policy.aliases) for h in observed_hosts(snapshot)}
    metadata = {m["id"]: m for m in host_matches.values()}
    host_tasks = collections.defaultdict(set)
    for tracker in snapshot.get("trackers", []):
        host_tasks[tracker["host"]].update(tracker["hashes"])
    structure = structure if structure is not None else prepare_structure(snapshot, policy)
    shared, ref_errors = structure["shared"], structure["ref_errors"]
    complete = snapshot.get("files_complete", False) and not ref_errors
    cross_groups, cross_members = multi_site_groups(structure["cross_references"], sites, complete, bool(snapshot.get("disk")))
    evidence = tracker_evidence(host_tasks, structure["labels"])
    default_rule = SiteRule(thresholds=policy.defaults)
    rows = []
    for t in snapshot["torrents"]:
        h = t["hash"]
        rules = [policy.sites.get(s, default_rule) for s in sites[h]]
        safe = safe_state(t)
        protected = any(r.mode == "keep" for r in rules)
        reasons, groups, anomalies = [], [], []
        if t.get("state") == "missingFiles":
            anomalies.append({"type": "missing", "label": "下载器报告缺文件；需核对磁盘挂载"})
        for tracker in snapshot.get("details", {}).get(h, []):
            msg = tracker.get("message", "")
            if tracker.get("status") == 4:
                deleted = any(x in msg.lower() for x in ("unregistered torrent", "torrent not registered", "torrent not found", "torrent does not exist", "torrent has been deleted", "种子不存在", "种子已被删除"))
                key = h + "|" + tracker["host"]
                ob = (observations or {}).get(key, {})
                persistent = ob.get("count", 0) >= 2 and ob.get("last", 0) - ob.get("first", 0) >= DAY
                anomalies.append({"type": "removed" if deleted else "persistent" if persistent else "tracker",
                                  "label": "站点返回种子不存在" if deleted else "持续 tracker 异常" if persistent else "当前 tracker 异常（待复查）",
                                  "host": tracker["host"], "message": msg})
        if anomalies:
            groups.append("anomaly")
        eligible = not protected and safe and (policy.include_cross_seed or h not in shared)
        if protected:
            reasons.append('本工具将 ' + ' / '.join(metadata.get(s, {}).get('name', s) for s, r in zip(sites[h], rules) if r.mode == 'keep') + ' 设置为完全保留')
        if not safe:
            reasons.append("未完成或正在检查／移动；不允许清理")
        if h in shared and not policy.include_cross_seed:
            reasons.append("跨站共用文件，辅种清理开关已关闭")
        age_base = max(t.get("added_on", 0), t.get("completion_on", 0))
        age = (now - age_base) / DAY if age_base > 0 else None
        filter_rules = [r for r in rules if r.mode != "exit"]
        protection_days = max((r.thresholds.protect_days for r in filter_rules), default=0)
        old_enough = protection_days == 0 or (age is not None and age >= protection_days)
        protection = None
        if eligible and all(r.mode == "exit" for r in rules):
            groups.append("exit")
        if eligible and filter_rules and old_enough and not t.get("upspeed", 0):
            thresholds = [r.thresholds for r in filter_rules]
            last = t.get("last_activity", 0)
            idle_days = (now - last) / DAY if last > 0 else None
            if idle_days is not None and all(r.idle_enabled and idle_days >= r.idle_days for r in thresholds):
                groups.append("idle")
                reasons.append(f"{idle_days:.0f} 天没有传输活动（下载或上传）")
            # Absence of seeding_time must not be treated as zero or inferred from age.
            seed = t.get("seeding_time")
            if seed is not None and t.get('ratio', -1) >= 0 and all(r.cumulative_enabled and seed / DAY >= r.seed_days
                    and t.get("uploaded", 0) <= r.uploaded_gib * GIB and t.get("ratio", 0) <= r.ratio for r in thresholds):
                groups.append("cumulative")
                reasons.append("累计做种时长达到阈值，上传量及分享率均偏低")
            if t.get('ratio', -1) >= 0 and all(r.large_enabled and t.get("size", 0) >= r.large_gib * GIB
                   and t.get("ratio", 0) <= r.large_ratio for r in thresholds):
                groups.append("large")
                reasons.append("任务逻辑体积及分享率命中大体积低回报规则")
        if filter_rules and not old_enough:
            protection_sites = [metadata.get(s, {}).get('name', s) for s, r in zip(sites[h], rules)
                                if r.mode != 'exit' and (age is None or age < r.thresholds.protect_days)
                                and r.thresholds.protect_days > 0]
            protection = {'days': protection_days, 'sites': protection_sites, 'age_days': age,
                          'remaining_days': max(0, protection_days - age) if age is not None else None,
                          'since': age_base or None,
                          'basis': '下载完成' if t.get('completion_on', 0) >= t.get('added_on', 0) else '加入下载器'}
            for station_id, rule in zip(sites[h], rules):
                days = rule.thresholds.protect_days
                if rule.mode == 'exit' or days == 0 or (age is not None and age >= days):
                    continue
                station = metadata.get(station_id, {}).get('name', station_id)
                if age is None:
                    reasons.append(f"{station}：本工具设置了 {days:g} 天新任务保护；下载器未提供加入时间和完成时间，无法判断是否到期")
                elif age < 0:
                    reasons.append(f"{station}：下载器记录的任务时间晚于当前快照时间，无法判断 {days:g} 天保护期是否到期")
                else:
                    remaining = f'{days - age:.1f}' if days - age >= .1 else '不到 0.1'
                    reasons.append(f"{station}：本工具设置了 {days:g} 天新任务保护；距{protection['basis']}约 {age:.1f} 天，还剩 {remaining} 天")
            eligible = False
        rows.append({**t, "sites": sites[h], "shared": h in shared, "protected": protected,
                     "release": resolve_clues(structure['release_clues'][h], release_mappings),
                     "selectable": safe,
                     "resource_eligible": not protected and safe and (not filter_rules or old_enough),
                     "eligible": eligible, "groups": groups, "reasons": reasons, "anomalies": anomalies,
                     "age_days": age, "protection": protection, "qb_labels": structure["labels"][h], "cross_group": cross_members.get(h)})
    site_rows = []
    for station in sorted({s for ss in sites.values() for s in ss}):
        members = [t for t in rows if station in t["sites"]]
        trackers = [a for a in snapshot.get("trackers", []) if host_matches[a["host"]]["id"] == station]
        hosts = sorted(h for h, m in host_matches.items() if m["id"] == station)
        meta = metadata.get(station, {"name": station, "aka": [], "match": "unknown"})
        bonus_summary, task_bonus = analyze_site_bonus(
            station, hosts, members, details=snapshot.get("details"), custom_rules=bonus_rules, now=now)
        for member in members:
            member.setdefault("bonus", {})[station] = task_bonus.get(member["hash"])
        site_rows.append({"id": station, "name": meta["name"], "aka": meta["aka"],
                          "icon": site_icon(station), "homepage": site_homepage(station),
                          "bonus": bonus_summary,
                          "qb_annotations": site_annotations(members),
                          "label_evidence": [item for host in hosts for item in evidence.get(host, [])],
                          "recognized": all(host_matches[h]["match"] not in ("unknown", "ambiguous") for h in hosts) and bool(hosts),
                          "matches": [{"host": h, **host_matches[h]} for h in hosts],
                          "count": len(members), "tracker_count": len({a["id"] for a in trackers}),
                          "hosts": hosts,
                          "suggestions": sorted([
                              {"id": other, "name": info["name"], "overlap": len(
                                  {t["hash"] for t in members} & {h for host, hashes in host_tasks.items()
                                   if host_matches[host]["id"] == other for h in hashes})}
                              for other, info in metadata.items()
                              if other != station and info["match"] not in ("unknown", "ambiguous")
                          ], key=lambda x: -x["overlap"])[:3] if meta["match"] in ("unknown", "ambiguous") else [],
                          "size": sum(t.get("size", 0) for t in members),
                          "uploaded": sum(t.get("uploaded", 0) for t in members),
                          "shared": sum(t["shared"] for t in members),
                          "anomalies": sum(bool(t["anomalies"]) for t in members),
                          "candidates": sum(t["eligible"] and bool(t["groups"]) for t in members),
                          "rule": policy.sites.get(station, default_rule).model_dump()})
    disk = snapshot.get("disk")
    disk_rows = [dict(f) for f in structure["disk_rows"]]
    storage = site_storage(disk_rows, sites) if disk else {}
    for s in site_rows:
        s["storage"] = storage.get(s["id"], {"allocated": 0, "shared": 0, "exclusive": 0, "files": 0}) if disk else None
        s['storage_coverage'] = combined_coverage([t['hash'] for t in rows if s['id'] in t['sites']], structure['storage_coverage'])
    resources = resource_groups(structure['cross_references'], rows, complete, bool(disk))
    for group in resources:
        group['storage_coverage'] = combined_coverage(group['hashes'], structure['storage_coverage'])
    return {"captured_at": now, "version": snapshot.get("version"), "demo": snapshot.get("demo", False),
            "protected_paths": snapshot.get('protected_paths', []),
            "downloaders": [{**d, 'tasks': sum(t.get('client_id', 'transmission' if t['hash'].startswith('tr:') else 'qb') == d['id'] for t in rows)}
                            for d in (snapshot.get('downloaders') or [{'id': key, 'name': 'Transmission' if key == 'transmission' else 'qBittorrent', 'version': snapshot.get('version')}
                                      for key in sorted({t.get('client_id', 'transmission' if t['hash'].startswith('tr:') else 'qb') for t in rows})])],
            "cache": {"qb_synced_at": now, "files_cached": len(snapshot.get('files', {})),
                      "trackers_cached": len(snapshot.get('details', {})),
                      "files_oldest_at": min(snapshot.get('file_checked_at', {}).values(), default=now),
                      "trackers_oldest_at": min(snapshot.get('tracker_checked_at', {}).values(), default=now),
                      "sync_stats": snapshot.get('sync_stats', {}), "needs_refresh": snapshot.get('needs_refresh', False),
                      "refresh_reason": (snapshot.get('refresh_reason') or snapshot.get('detail_errors', {}).get('changed') or '数据需要更新，请同步下载器变化后继续审核。') if snapshot.get('needs_refresh') else '',
                      "disk_scanned_at": (disk or {}).get('scanned_at', now if disk else None),
                      "disk_scope_pending": snapshot.get('disk_scope_pending', []),
                      "disk_scope_updated_at": (disk or {}).get('scope_updated_at'),
                      "disk_stats": (disk or {}).get('sync_stats', {}), "disk_cached": len((disk or {}).get('files', []))},
            "tasks": rows, "sites": site_rows, "disk_files": disk_rows,
            "cross_seed": {"groups": cross_groups, "task_count": len(cross_members), "complete": bool(complete),
                           "site_count": len({s for g in cross_groups for s in g["sites"]}),
                           "resources": resources},
            "orphan_estimate": storage_estimate([f for f in disk_rows if f["orphan"]]) if disk else None,
            "roots": structure["roots"], "discovered_roots": discovered_roots(snapshot, policy), "qb_metadata": structure["label_summary"], "files_complete": snapshot.get("files_complete", False) and not ref_errors,
            "detail_errors": len(snapshot.get("detail_errors", {})) + len(ref_errors),
            "site_catalog": {"source": "PT-depiler", "revision": CATALOG["revision"], "entries": len(CATALOG["sites"]),
                             "definitions": [{"id": key, "name": s["name"], "aka": s.get("aka", []), "icon": site_icon(key)} for key, s in BY_ID.items()],
                             "recognized_sites": sum(s["recognized"] for s in site_rows),
                             "matched_hosts": sum(m["match"] not in ("unknown", "ambiguous") for m in host_matches.values()),
                             "total_hosts": len(host_matches), "unmatched_hosts": [h for h, m in host_matches.items() if m["match"] in ("unknown", "ambiguous")]},
            "disk_errors": disk.get("errors", []) if disk else [], "disk_scanned": bool(disk),
            "summary": {"tasks": len(rows), "sites": len(site_rows), "trackers": len(snapshot.get("trackers", [])),
                        "logical_size": sum(t.get("size", 0) for t in rows),
                        "shared_tasks": len(shared), "orphans": sum(f["orphan"] for f in disk_rows),
                        "candidate_tasks": sum(t["eligible"] and bool(t["groups"]) for t in rows)}}


def site_storage(files, task_stations):
    """Allocated blocks, deduplicated by inode within a site, shared across sites."""
    inodes = {}
    for f in files:
        if f.get("kind") != "file":
            continue
        key = file_key(f)
        group = inodes.setdefault(key, {"allocated": 0, "sites": set()})
        group["allocated"] = max(group["allocated"], f.get("allocated", f["size"]))
        for h in f["refs"]:
            group["sites"].update(task_stations.get(h, []))
    result = collections.defaultdict(lambda: {"allocated": 0, "shared": 0, "exclusive": 0, "files": 0})
    for group in inodes.values():
        for station in group["sites"]:
            s = result[station]
            s["allocated"] += group["allocated"]
            s["shared" if len(group["sites"]) > 1 else "exclusive"] += group["allocated"]
            s["files"] += 1
    return dict(result)


def storage_estimate(files):
    result = dict(estimated_reclaim=0, retained_by_hardlinks=0, logical_deleted=0)
    for group in allocations(files).values():
        for key, value in group.stats().items():
            result[key] += value
    return result


def emptied_directories(files, disk, refs, selected, roots):
    """Only ancestors affected by approved files, never scan roots or unrelated empties."""
    def parents(path):
        path = posixpath.dirname(path)
        while path not in roots and path != '/' and any(under(path, root) for root in roots):
            yield path
            path = posixpath.dirname(path)
    requested = {f['path'] for f in files}
    candidates = {p for f in files for p in parents(f['path'])}
    blocked = {p for f in disk.get('files', []) if f['path'] not in requested for p in parents(f['path'])}
    blocked.update(p for path, hashes in refs.items() if hashes - selected for p in parents(path))
    for path in disk.get('skipped', []):
        blocked.add(path)
        blocked.update(parents(path))
    return sorted([d for d in disk.get('directories', []) if d['path'] in candidates - blocked and d.get('kind') == 'directory'],
                  key=lambda d: (-d['path'].count('/'), d['path']))


def retained_unscanned_paths(disk, refs, retained):
    """References hidden by scan exclusions or links need a metadata-only check."""
    links = {f['path'] for f in disk.get('files', []) if f.get('kind') == 'link'}
    skipped = list(disk.get('skipped', [])) + list(disk.get('excludes', []))
    skipped.extend(e.get('path') or '/' for e in disk.get('errors', []))
    roots = disk.get('roots', [] if not disk else None)
    skipped_index = PathIndex(skipped)
    root_index = PathIndex(roots) if roots is not None else None
    return sorted(path for path, hashes in refs.items() if hashes & retained
                  and (path in links or skipped_index.covers(path)
                       or root_index is not None and not root_index.covers(path)))


def protect_resolved_references(refs, paths, retained, resolver):
    if not paths:
        return
    if resolver is None:
        raise ValueError('需要通过 SSH 核对保留任务当前引用的实际文件：' + paths[0])
    checks = {r['path']: r for r in resolver(paths)}
    errors = []
    for path in paths:
        item = checks.get(path, {})
        if item.get('status') == 'missing':
            continue
        if item.get('status') != 'file' or not item.get('target'):
            errors.append(path + '（' + item.get('reason', '未返回有效核对结果') + '）')
            continue
        refs.setdefault(norm(item['target']), set()).update(refs[path] & retained)
    if errors:
        detail = '；'.join(errors[:3]) + (f'；另有 {len(errors) - 3} 项' if len(errors) > 3 else '')
        raise ValueError('无法核对保留任务的实际文件，尚未生成删除清单：' + detail
                         + '。请检查路径、挂载或 SSH 读取权限，也可先只移除任务')


def preflight_tasks(snapshot, policy, plan):
    """Refresh current tasks capable of naming the approved files.

    File renames do not change qB's summary, so every task sharing an affected
    save/download root is relevant, even when its cached file list is disjoint.
    References behind excluded/link paths are always included as well.
    """
    if not plan['files']:
        return []
    paths = PathIndex(f['path'] for f in plan['files'])
    refs, errors = file_refs(snapshot, policy)
    if errors:
        raise ValueError('文件引用清单不完整，请先同步任务明细')
    ambiguous = retained_unscanned_paths(snapshot.get('disk') or {}, refs, {t['hash'] for t in snapshot['torrents']})
    required = set(plan['hashes'])
    for path in ambiguous:
        required.update(refs[path])
    affected_bases, base_cache = {}, {}
    for t in snapshot['torrents']:
        bases = []
        for field in ('save_path', 'download_path'):
            if raw := t.get(field):
                if raw not in base_cache:
                    base_cache[raw] = mapped(raw, policy)
                bases.append(base_cache[raw])
        for base in bases:
            if base not in affected_bases:
                affected_bases[base] = paths.has_descendant(base)
        if not bases or any(affected_bases[base] for base in bases):
            required.add(t['hash'])
    return [t for t in snapshot['torrents'] if t['hash'] in required]


def make_plan(snapshot, policy, selection, observations=None, reference_resolver=None, file_inspector=None, progress=None):
    progress = progress or (lambda *args: None)
    progress(0, 3, '读取本地任务清单，计算共享关系与保护规则')
    if snapshot.get('needs_refresh'):
        raise ValueError('缓存或连接范围已变化；请先同步下载器变化，再生成新的审核清单')
    result = analyze(snapshot, policy, observations)
    if not result["files_complete"]:
        raise ValueError("请先完成任务明细扫描；文件引用未完整读取，无法生成清理计划")
    task_by_hash = {t["hash"]: t for t in result["tasks"]}
    selected = set(selection.hashes)
    if selection.resource_ids:
        if selected or selection.orphan_paths:
            raise ValueError('资源清理请使用独立清单，不混入其他页面的任务或残留文件')
        groups = {g['id']: g for g in result['cross_seed']['resources']}
        if any(i not in groups for i in selection.resource_ids):
            raise ValueError('资源共用关系已变化，请重新筛选')
        for ident in selection.resource_ids:
            group = groups[ident]
            if set(group['sites']) & set(selection.keep_sites):
                raise ValueError('所选资源仍有希望保留的站点做种，已阻止清理')
            if not group['eligible'] and not (selection.allow_protected and group['selectable']):
                raise ValueError('所选资源含完全保留、保护期或不允许清理的任务')
            selected.update(group['hashes'])
    if not selected.issubset(task_by_hash):
        raise ValueError("所选任务已变化，请刷新")
    overridden_tasks = []
    for h in sorted(selected):
        task = task_by_hash[h]
        if not task['selectable']:
            raise ValueError('所选任务尚未完成或正在检查／移动，暂不能安全清理：' + task['name'])
        if not task["resource_eligible" if selection.resource_ids else "eligible"]:
            if not selection.allow_protected:
                raise ValueError("所选任务包含受保护、不允许清理或共享文件开关排除的任务")
            reasons = task['reasons']
            if selection.resource_ids:
                reasons = [r for r in reasons if '辅种清理开关' not in r]
            overridden_tasks.append({'hash': h, 'name': task['name'], 'sites': task['sites'], 'reasons': reasons,
                                     'protection': task.get('protection')})
    progress(1, 3, f'核对 {len(selected)} 个所选任务的文件及保留任务引用')
    inventory = collections.defaultdict(set)
    refs, _ = file_refs(snapshot, policy, inventory)
    declared = {path for h in selected for path, _ in inventory[h]}
    source_disk = snapshot.get('disk') or {}
    if selection.orphan_paths and (not source_disk or result['disk_errors']):
        raise ValueError("请完成无错误的磁盘扫描后再选择删除文件")
    disk = {f["path"]: f for f in result["disk_files"]}
    requested = set(selection.orphan_paths)
    if any(p not in disk or not disk[p]["orphan"] for p in requested):
        raise ValueError("所选未关联文件已不符合条件，请重新扫描")
    roots = result['roots']
    scoped_paths, scoped_dirs, missing = set(), [], []
    hard_excludes = sorted(mapped(p, policy) for p in snapshot.get('protected_paths', []))
    reference_disk = {**source_disk, 'excludes': sorted(set(source_disk.get('excludes', [])) | set(policy.exclude_paths) | set(hard_excludes))}
    if not source_disk:
        reference_disk['roots'] = []
    if selection.delete_task_files:
        # Directory settings govern occupancy scans, not task visibility or a
        # concrete reviewed cleanup. Inspect only selected, unmeasured references.
        unmeasured = set(retained_unscanned_paths(reference_disk, refs, selected))
        if unmeasured:
            if not selection.allow_unmeasured or file_inspector is None:
                raise ValueError('部分目录未统计；请核对所选种子文件并在清理预览中二次确认')
            inspection_roots = sorted({mapped(t[field], policy) for t in snapshot['torrents'] if t['hash'] in selected
                                       for field in ('save_path', 'download_path') if t.get(field)})
            progress(1, 3, f'通过 SSH 核对 {len(unmeasured)} 个未统计路径，等待 NAS 返回文件信息')
            checked = file_inspector(sorted(unmeasured), inspection_roots, hard_excludes)
            items = {item['path']: item for item in checked.get('results', [])}
            for path in sorted(unmeasured):
                item = items.get(path, {})
                disk.pop(path, None)
                if item.get('status') == 'missing':
                    if path in declared:
                        missing.append(path)
                    continue
                f = item.get('file', {})
                if item.get('status') != 'file' or f.get('path') != path or f.get('kind') != 'file':
                    raise ValueError('无法核对所选文件：' + path + '（' + item.get('reason', '未返回有效文件信息') + '）；尚未生成删除清单')
                disk[path] = f
                scoped_paths.add(path)
            scoped_dirs = checked.get('directories', [])
            roots = sorted(set(roots) | set(inspection_roots))
    protected_files = []
    if selection.delete_task_files:
        for path, hashes in refs.items():
            if hashes & selected and path in disk:
                if hashes - selected:
                    protected_files.append({"path": path, "retained_by": sorted(hashes - selected)})
                elif disk[path].get("kind") == "file":
                    requested.add(path)
    reference_paths = []
    if requested:
        retained = set(task_by_hash) - selected
        # Cached regular files (or their parents) may have become symlinks since
        # scanning. Resolve all CURRENT retained references, never enumerate a root.
        reference_paths = sorted(path for path, hashes in refs.items() if hashes & retained)
        if reference_paths:
            progress(1, 3, f'通过 SSH 核对 {len(reference_paths)} 个保留任务路径，确认是否共用待删文件')
        protect_resolved_references(refs, reference_paths, retained, reference_resolver)
        for path in sorted(requested):
            if refs.get(path, set()) - selected:
                protected_files.append({'path': path, 'retained_by': sorted(refs[path] - selected)})
        requested = {path for path in requested if not refs.get(path, set()) - selected}
    progress(2, 3, '汇总待删文件、空目录与去重后的可释放空间')
    files = [disk[p] for p in sorted(requested)]
    if not selected and not files and not protected_files:
        raise ValueError("请先选择任务或未关联文件")
    directory_rows = {d['path']: d for d in source_disk.get('directories', [])}
    directory_rows.update({d['path']: d for d in scoped_dirs})
    directory_disk = {**source_disk, 'files': list(disk.values()), 'directories': list(directory_rows.values()),
                      'skipped': [p for p in source_disk.get('skipped', []) if p not in {d['path'] for d in scoped_dirs}]}
    directories = emptied_directories(files, directory_disk, refs, selected, roots)
    scoped_files = sorted(requested & scoped_paths)
    scope_directories = sorted(d['path'] for d in directories if d['path'] in {v['path'] for v in scoped_dirs})
    return {"created_at": time.time(), "hashes": sorted(selected),
            "tasks": [{"hash": h, "name": task_by_hash[h]["name"], "sites": task_by_hash[h]["sites"]} for h in sorted(selected)],
            "files": files, "directories": directories, "protected_files": protected_files, "selection": selection.model_dump(),
            "reference_paths": reference_paths,
            "unmeasured_files": scoped_files, "unmeasured_directories": scope_directories,
            "checked_missing": missing, "hard_excludes": hard_excludes,
            "overridden_tasks": overridden_tasks,
            "stats": storage_estimate(files), "roots": roots, "demo": snapshot.get("demo", False),
            "policy_digest": hashlib.sha256(json.dumps(policy.model_dump(), sort_keys=True).encode()).hexdigest()}
