"""Group task references for the multi-site review list, without inferring by title."""
import collections
import hashlib
from .releases import combine_releases


def reference_groups(snapshot, refs, disk_rows, inventory=None):
    tasks = {t["hash"]: t for t in snapshot["torrents"]}
    parent = {h: h for h in tasks}

    def find(h):
        while parent[h] != h:
            parent[h] = parent[parent[h]]
            h = parent[h]
        return h

    def union(hashes):
        hashes = [h for h in hashes if h in parent]
        if hashes:
            first = find(hashes[0])
            for h in hashes[1:]:
                parent[find(h)] = first

    for hashes in refs.values():
        union(hashes)
    # Different hardlink paths still address the same physical file.
    inodes = collections.defaultdict(set)
    for f in disk_rows:
        if f.get("kind") == "file" and f.get("dev") is not None and f.get("ino") is not None:
            inodes[(f["dev"], f["ino"])].update(refs.get(f["path"], ()))
    for hashes in inodes.values():
        union(hashes)
    grouped = collections.defaultdict(list)
    for h in tasks:
        grouped[find(h)].append(h)
    groups = []
    task_groups = {}
    for hashes in grouped.values():
        hashes = sorted(hashes)
        ident = hashlib.sha256("|".join(hashes).encode()).hexdigest()[:24]
        groups.append({"id": ident, "hashes": hashes, "allocated": 0, "disk_files": 0,
                       "estimated_reclaim": 0, "retained_by_hardlinks": 0, "logical_deleted": 0})
        task_groups.update({h: ident for h in hashes})
    by_id = {g["id"]: g for g in groups}
    seen = set()
    owned_links = {}
    for f in disk_rows:
        if f.get("kind") != "file":
            continue
        hashes = refs.get(f["path"], ())
        ids = {task_groups[h] for h in hashes if h in task_groups}
        key = (f["dev"], f["ino"]) if f.get("dev") is not None and f.get("ino") is not None else f["path"]
        for ident in ids:
            entry = owned_links.setdefault((ident, key), {'paths': set(), 'allocated': 0, 'nlink': 1})
            if f['path'] not in entry['paths']:
                by_id[ident]['logical_deleted'] += f.get('size', 0)
            entry['paths'].add(f['path'])
            entry['allocated'] = max(entry['allocated'], f.get('allocated', f.get('size', 0)))
            entry['nlink'] = max(entry['nlink'], f.get('nlink', 1))
            if (ident, key) not in seen:
                seen.add((ident, key))
                by_id[ident]["allocated"] += f.get("allocated", f.get("size", 0))
                by_id[ident]["disk_files"] += 1
    for (ident, _), entry in owned_links.items():
        field = 'estimated_reclaim' if entry['nlink'] <= len(entry['paths']) else 'retained_by_hardlinks'
        by_id[ident][field] += entry['allocated']
    classify_sharing(groups, inventory or {}, disk_rows)
    return {"groups": groups, "task_groups": task_groups}


def classify_sharing(groups, inventory, disk_rows):
    """Compare declared file sets in linear time; never read or hash NAS contents."""
    identities = {f['path']: ('inode', f['dev'], f['ino']) for f in disk_rows
                  if f.get('kind') == 'file' and f.get('dev') is not None and f.get('ino') is not None}
    for group in groups:
        counts, sizes, paths, layouts = collections.Counter(), collections.defaultdict(set), {}, set()
        member_counts = {}
        unknown = False
        for h in group['hashes']:
            files = inventory.get(h, set())
            unknown |= not files or any(size is None for _, size in files)
            tokens = set()
            for path, size in files:
                key = identities.get(path, ('path', path))
                tokens.add(key)
                sizes[key].add(size)
                paths.setdefault(key, path)
            counts.update(tokens)
            member_counts[h] = len(tokens)
            layouts.add(frozenset(tokens))
        unknown |= any(len(values) > 1 for values in sizes.values())
        # A generated temporary-file alias alone is not evidence that declared
        # file sets share actual files. Keep the conservative group, label unknown.
        unknown |= len(group['hashes']) > 1 and not any(n > 1 for n in counts.values())
        kind = ('unknown' if unknown else 'single' if len(group['hashes']) == 1
                else 'full' if len(layouts) == 1 else 'partial')
        group.update(sharing=kind, file_layouts=len(layouts), unique_files=len(counts),
                     shared_files=sum(n > 1 for n in counts.values()),
                     common_files=sum(n == len(group['hashes']) for n in counts.values()),
                     member_file_counts=member_counts,
                     shared_samples=[{'path': paths[key], 'task_count': count}
                                     for key, count in counts.items() if count > 1][:3])


def multi_site_groups(structure, task_stations, complete, disk_scanned):
    result, membership = [], {}
    if not complete:
        return result, membership
    for source in structure["groups"]:
        sites = sorted({s for h in source["hashes"] for s in task_stations.get(h, [])})
        if len(sites) < 2:
            continue
        group = {**source, "sites": sites, "task_count": len(source["hashes"]),
                 "site_count": len(sites), "allocated": source["allocated"] if disk_scanned else None,
                 "kind": "shared_files" if len(source["hashes"]) > 1 else "multi_tracker"}
        result.append(group)
        membership.update({h: group["id"] for h in group["hashes"]})
    return sorted(result, key=lambda g: (-g["task_count"], g["id"])), membership


def resource_groups(structure, rows, complete, disk_scanned):
    if not complete:
        return []
    tasks = {t['hash']: t for t in rows}
    result = []
    for group in structure['groups']:
        members = [tasks[h] for h in group['hashes']]
        sites = sorted({s for t in members for s in t['sites']})
        result.append({**group, 'sites': sites, 'task_count': len(members), 'site_count': len(sites),
                       'release': combine_releases(t['release'] for t in members),
                       'representative': members[0]['hash'], 'logical_size': max(t.get('size', 0) for t in members),
                       'uploaded': sum(t.get('uploaded', 0) for t in members),
                       'allocated': group['allocated'] if disk_scanned else None,
                       'estimated_reclaim': group['estimated_reclaim'] if disk_scanned else None,
                       'retained_by_hardlinks': group['retained_by_hardlinks'] if disk_scanned else None,
                       'eligible': all(t['resource_eligible'] for t in members),
                       'selectable': all(t['selectable'] for t in members),
                       'blocked_tasks': [t['hash'] for t in members if not t['resource_eligible']]})
    return sorted(result, key=lambda g: (-(g['allocated'] if g['allocated'] is not None else g['logical_size']), g['id']))
