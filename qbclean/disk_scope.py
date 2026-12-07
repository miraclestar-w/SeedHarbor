"""Reuse measured directories while scanning only newly included ranges."""
import time
from .paths import within


def compact(paths, excludes=()):
    paths = {p for p in paths if not any(within(p, e) for e in excludes)}
    return sorted(p for p in paths if not any(p != r and within(p, r) for r in paths))


def intersection(left, right):
    return compact([a if within(a, b) else b for a in left for b in right
                    if within(a, b) or within(b, a)])


def additions(disk, roots, excludes):
    roots = compact(roots, excludes)
    if not disk:
        return [{'roots': roots, 'excludes': list(excludes)}] if roots else []
    old_excludes = disk.get('excludes', excludes)
    old_roots = compact(disk.get('roots', roots), old_excludes)
    outer = [r for r in roots if not any(within(r, old) for old in old_roots)]
    holes = compact(intersection(intersection(old_excludes, old_roots), roots), excludes)
    requests = []
    if outer:
        requests.append({'roots': outer, 'excludes': compact([*excludes, *old_roots])})
    if holes:
        requests.append({'roots': holes, 'excludes': list(excludes)})
    return requests


def project(disk, roots, excludes):
    """Keep coverage honest: newly included paths remain outside measured roots."""
    if not disk:
        return None
    covered = compact(intersection(disk.get('roots', roots), roots), [*disk.get('excludes', excludes), *excludes])
    if not covered:
        return None
    omitted = compact([*disk.get('excludes', excludes), *excludes])
    if covered == disk.get('roots') and omitted == disk.get('excludes'):
        return disk
    def included(path):
        return any(within(path, r) for r in covered) and not any(within(path, e) for e in omitted)
    def relevant(path):
        return any(within(path, r) or within(r, path) for r in covered) and not any(within(path, e) for e in omitted)
    return {**disk, 'roots': covered, 'excludes': omitted,
            'files': [f for f in disk.get('files', []) if included(f['path'])],
            'directories': [d for d in disk.get('directories', []) if included(d['path'])],
            'errors': [e for e in disk.get('errors', []) if relevant(e.get('path') or '/')],
            'skipped': [p for p in disk.get('skipped', []) if relevant(p)]}


def extend(disk, roots, excludes, results):
    """Combine disjoint scope scans without dropping old files or scan errors."""
    base = project(disk, roots, excludes) or {}
    value = {**base, 'roots': compact(roots, excludes), 'excludes': list(excludes)}
    for key in ('files', 'directories'):
        rows = {f['path']: f for f in base.get(key, [])}
        for request, result in results:
            rows.update((f['path'], f) for f in result.get(key, []))
        value[key] = list(rows.values())
    def revisited(path):
        return any(any(within(path, root) for root in request['roots'])
                   and not any(within(path, e) for e in request['excludes']) for request, _ in results)
    value['errors'] = [e for e in base.get('errors', []) if not revisited(e.get('path') or '/')]
    skipped = {p for p in base.get('skipped', []) if not revisited(p)}
    for request, result in results:
        value['errors'].extend(result.get('errors', []))
        # Old subtrees skipped deliberately by this scan are still measured.
        masks = [e for e in request['excludes'] if e not in excludes]
        skipped.update(p for p in result.get('skipped', []) if not any(within(p, m) for m in masks))
    value['skipped'] = sorted(skipped)
    value['scanned_at'] = base.get('scanned_at', time.time())
    value['scope_updated_at'] = time.time()
    value['sync_stats'] = {'reused': len(base.get('files', [])),
                           'checked': sum(r.get('sync_stats', {}).get('checked', len(r.get('files', []))) for _, r in results),
                           'updated': sum(len(r.get('files', [])) for _, r in results), 'scope_only': True}
    return value
