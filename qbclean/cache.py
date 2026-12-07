"""Persistent audit snapshots. Cached display data never replaces execution checks."""
import time

FILE_TTL = 24 * 3600
TRACKER_TTL = 6 * 3600


def file_identity(task):
    fields = ('hash', 'added_on', 'name', 'save_path', 'content_path', 'download_path',
              'size', 'total_size', 'progress', 'edit_date')
    return tuple(task.get(k) for k in fields)


def stable(task):
    return (task.get('progress', 0) >= 1 and
            not any(x in task.get('state', '').lower() for x in ('checking', 'moving', 'meta', 'allocating', 'missing', 'error')))


def tracker_ids(snapshot):
    result = {}
    for tracker in snapshot.get('trackers', []):
        for h in tracker['hashes']:
            result.setdefault(h, set()).add(tracker['id'])
    return result


def merge_snapshot(fresh, previous):
    """Keep only details whose owning task still matches. Do not advance cache ages."""
    previous = previous or {}
    old = {t['hash']: t for t in previous.get('torrents', [])}
    old_trackers, new_trackers = tracker_ids(previous), tracker_ids(fresh)
    files, details, file_times, tracker_times = {}, {}, {}, {}
    for t in fresh['torrents']:
        h = t['hash']
        if h not in old or not stable(t) or not stable(old[h]) or file_identity(t) != file_identity(old[h]):
            continue
        if previous.get('files', {}).get(h):
            files[h] = previous['files'][h]
            file_times[h] = previous.get('file_checked_at', {}).get(h, previous.get('captured_at', 0))
        if h in previous.get('details', {}) and old_trackers.get(h) == new_trackers.get(h):
            details[h] = previous['details'][h]
            tracker_times[h] = previous.get('tracker_checked_at', {}).get(h, previous.get('captured_at', 0))
    fresh.update(files=files, details=details, file_checked_at=file_times, tracker_checked_at=tracker_times,
                 files_complete=len(files) == len(fresh['torrents']), disk=previous.get('disk'),
                 needs_refresh=False, refresh_reason='',
                 details_initialized=bool(previous.get('details_initialized') or previous.get('files')))
    fresh['cleanup_checkpoint'] = previous.get('cleanup_checkpoint', 0)
    current = {t['hash'] for t in fresh['torrents']}
    fresh['sync_stats'] = {'added': len(current - old.keys()), 'removed': len(old.keys() - current),
                           'files_reused': len(files), 'files_fetched': 0, 'trackers_reused': len(details),
                           'trackers_fetched': 0, 'finished_at': time.time()}
    return fresh


def disk_scope_matches(disk, roots, excludes):
    # Older snapshots did not record excludes. Their current scope is adopted once.
    def effective(paths):
        included = {p for p in paths if not any(p == e or p.startswith(e.rstrip('/') + '/') for e in excludes)}
        return {p for p in included if not any(p != r and p.startswith(r.rstrip('/') + '/') for r in included)}
    return bool(disk) and effective(disk.get('roots', roots)) == effective(roots) and set(disk.get('excludes', excludes)) == set(excludes)


def merge_disk(previous, result):
    merged = {k: v for k, v in result.items() if k not in ('delta', 'removed', 'directory_delta', 'removed_directories')}
    for key, flag, removed in (('files', 'delta', 'removed'), ('directories', 'directory_delta', 'removed_directories')):
        if result.get(flag):
            rows = {f['path']: f for f in (previous or {}).get(key, [])}
            for path in result.get(removed, []):
                rows.pop(path, None)
            rows.update((f['path'], f) for f in result.get(key, []))
            merged[key] = list(rows.values())
    return merged


def after_cleanup(snapshot, report):
    """Apply only confirmed outcomes; retain the rest for the next comparison."""
    if not snapshot:
        return None
    removed, deleted = set(report['removed_tasks']), set(report['deleted_files'])
    result = dict(snapshot)
    result['torrents'] = [t for t in snapshot['torrents'] if t['hash'] not in removed]
    for key in ('files', 'details', 'file_checked_at', 'tracker_checked_at', 'detail_errors'):
        result[key] = {h: v for h, v in snapshot.get(key, {}).items() if h not in removed}
    result['trackers'] = [{**t, 'hashes': [h for h in t['hashes'] if h not in removed]}
                          for t in snapshot.get('trackers', []) if set(t['hashes']) - removed]
    if snapshot.get('disk'):
        inodes = {(r['dev'], r['ino']): r for r in report.get('inode_updates', [])}
        updates = report.get('disk_updates', {})
        files = []
        for f in snapshot['disk']['files']:
            if f['path'] in deleted or f['path'] in updates and updates[f['path']] is None:
                continue
            inode = inodes.get((f.get('dev'), f.get('ino')), {})
            files.append(updates.get(f['path']) or {**f, **{k: inode[k] for k in ('nlink', 'ctime_ns') if k in inode}})
        result['disk'] = {**snapshot['disk'], 'files': files,
                          'directories': [d for d in snapshot['disk'].get('directories', []) if d['path'] not in set(report.get('removed_directories', []))]}
    result['needs_refresh'] = True
    result['refresh_reason'] = '清理结果已保存，请同步下载器变化后继续审核。'
    result['cleanup_at'] = time.time()
    result['cleanup_checkpoint'] = report.get('checkpoint_at', 0)
    return result
