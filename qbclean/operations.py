"""Durable mutation journal. Reconciliation only observes; it never retries writes."""
import time
from .results import path_observations


def pending(report):
    return [op for op in report.get('operations', []) if op.get('pending')]


def begin(report, kind, items, checkpoint):
    op = {'kind': kind, 'items': items, 'pending': list(items), 'started': time.time()}
    report.setdefault('operations', []).append(op)
    checkpoint()  # Must reach disk before the remote write is issued.
    return op


def confirm(report, op, ident, *, stat=None, recovered=False):
    key = {'tasks': 'removed_tasks', 'files': 'deleted_files', 'directories': 'removed_directories'}[op['kind']]
    if ident not in report[key]:
        report[key].append(ident)
    if ident in op['pending']:
        op['pending'].remove(ident)
    report.get('recovery_paths', {}).pop(ident, None)
    if stat and stat.get('after_unlink'):
        report.setdefault('inode_updates', []).append({k: stat[k] for k in ('dev', 'ino')} | stat['after_unlink'])
    if recovered:
        op.setdefault('verified_absent', []).append(ident)


def reconcile(report, task_reader, path_reader, checkpoint):
    """Account for current absence/presence, without resuming the cleanup."""
    for op in pending(report):
        try:
            if op['kind'] == 'tasks':
                present = {t['hash'] for t in task_reader()}
                absent = set(op['pending']) - present
                present &= set(op['pending'])
            else:
                rows = list(path_observations(path_reader(list(op['pending']))['results']).values())
                absent = {r['path'] for r in rows if r.get('status') == 'missing'} & set(op['pending'])
                present = {r['path'] for r in rows if r.get('status') == 'present'} & set(op['pending'])
                updates = report.setdefault('disk_updates', {})
                for row in rows:
                    if row['path'] in present:
                        updates[row['path']] = row['file']
                    if row['path'] in op['pending'] and row.get('status') == 'recovery':
                        report.setdefault('recovery_paths', {})[row['path']] = row['recovery_path']
                for ident in absent | present:
                    report.get('recovery_paths', {}).pop(ident, None)
            for ident in sorted(absent):
                confirm(report, op, ident, recovered=True)
            for ident in sorted(present):
                op['pending'].remove(ident)
                op.setdefault('verified_present', []).append(ident)
                report['skipped'].append({'path': ident, 'reason': '通信中断后核对：仍存在，未计为完成；本次不会重试删除'})
            op['last_checked'] = time.time()
            op.pop('check_error', None)
        except Exception as exc:
            op['check_error'] = type(exc).__name__
        checkpoint()
    return not pending(report)
