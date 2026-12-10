"""Cleanup outcomes are separate from filesystem-wide space observations."""
import time


def path_observations(rows):
    """Repeated paths make that observation ambiguous, regardless of row order."""
    found = {}
    for row in rows:
        path = row['path']
        found[path] = {'path': path, 'status': 'unknown'} if path in found else row
    return found


def space_summary(report):
    measurement = report.get('space') or {}
    before, after = measurement.get('before') or {}, measurement.get('after') or {}
    observed = {(v['dev'], v['fsid']): v for v in after.get('volumes', [])}
    rows = []
    for original in before.get('volumes', []):
        final = observed.get((original['dev'], original['fsid']))
        comparable = final is not None and final.get('total') == original.get('total')
        rows.append({'path': original['path'], 'dev': original['dev'], 'total': original['total'],
                     'before': original['available'], 'after': final['available'] if final else None,
                     'change': final['available'] - original['available'] if comparable else None,
                     'before_at': original['checked_at'], 'after_at': final['checked_at'] if final else None,
                     'status': 'measured' if comparable else 'changed' if final else 'unavailable'})
    errors = [*before.get('errors', []), *after.get('errors', [])]
    complete = bool(rows) and all(r['change'] is not None for r in rows) and not errors and not measurement.get('error')
    return {'volumes': rows, 'errors': errors, 'status': 'measured' if complete else 'partial' if rows else 'unrecorded',
            'net_change': sum(r['change'] for r in rows) if complete else None,
            'message': measurement.get('error', ''), 'last_checked': after.get('checked_at')}


def verification(report, task_reader, path_reader):
    """Check historical successes for current absence, without rewriting history."""
    results = {'checked_at': time.time(), 'tasks': [], 'files': [], 'directories': [], 'errors': []}
    if report.get('removed_tasks'):
        try:
            present = {t['hash'] for t in task_reader()}
            results['tasks'] = [{'id': h, 'status': 'present' if h in present else 'absent'} for h in report['removed_tasks']]
        except Exception as exc:
            results['errors'].append({'kind': 'tasks', 'reason': type(exc).__name__})
            results['tasks'] = [{'id': h, 'status': 'unknown'} for h in report['removed_tasks']]
    paths = list(dict.fromkeys([*report.get('deleted_files', []), *report.get('removed_directories', [])]))
    if paths:
        try:
            found = path_observations(path_reader(paths)['results'])
            for kind, key in [('files', 'deleted_files'), ('directories', 'removed_directories')]:
                for path in report.get(key, []):
                    row = found.get(path, {})
                    results[kind].append({'id': path, 'status': {'missing': 'absent', 'present': 'present'}.get(row.get('status'), 'unknown')})
        except Exception as exc:
            results['errors'].append({'kind': 'paths', 'reason': type(exc).__name__})
            for kind, key in [('files', 'deleted_files'), ('directories', 'removed_directories')]:
                results[kind] = [{'id': p, 'status': 'unknown'} for p in report.get(key, [])]
    rows = [*results['tasks'], *results['files'], *results['directories']]
    results['absent'] = sum(r['status'] == 'absent' for r in rows)
    results['present'] = sum(r['status'] == 'present' for r in rows)
    results['unknown'] = sum(r['status'] == 'unknown' for r in rows)
    results['status'] = 'unavailable' if results['errors'] or results['unknown'] else 'changed' if results['present'] else 'verified'
    return results
