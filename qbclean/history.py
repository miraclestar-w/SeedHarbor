"""Human-readable views over existing local execution records and reviewed plans."""
import hashlib
import json
import re
import threading
from .engine import storage_estimate
from .operations import pending
from .results import space_summary

_TOTALS_LOCK = threading.Lock()
_TOTALS_MEM_CACHE: dict[str, tuple[str, dict]] = {}


def load(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def valid_id(ident):
    return isinstance(ident, str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,100}', ident))


def summary(report, running=False):
    status = report.get('status', 'error')
    if status == 'running' and not running:
        status = 'interrupted'
    unknown = sum(len(op['pending']) for op in pending(report))
    if not running and (unknown or report.get('pending_metadata')):
        status = 'unknown'
    return {'id': report['plan_id'], 'started': report.get('started'), 'finished': report.get('finished'),
            'status': status, 'error': report.get('error', ''), 'pending': unknown,
            'pending_metadata': len(report.get('pending_metadata', [])),
            **{key: len(report.get(key, [])) for key in ('removed_tasks', 'deleted_files', 'removed_directories', 'kept_directories', 'skipped')}}


def records(directory, current=None, running=False):
    found = {}
    reports = {}
    for path in directory.glob('execution-*.json'):
        report = load(path)
        if report and valid_id(report.get('plan_id')):
            reports[report['plan_id']] = report
    if current and valid_id(current.get('plan_id')):
        if current.get('checkpoint_at', 0) >= reports.get(current['plan_id'], {}).get('checkpoint_at', 0):
            reports[current['plan_id']] = current
    for ident, report in reports.items():
        found[ident] = summary(report, running and current is not None and current.get('plan_id') == ident)
    for ident in (load(directory / 'history-archived-totals.json') or {}):
        found.pop(ident, None)
    return sorted(found.values(), key=lambda row: row.get('started') or 0, reverse=True)


def detail(directory, ident, current=None, running=False):
    if not valid_id(ident):
        return None
    if ident in (load(directory / 'history-archived-totals.json') or {}):
        return None
    report = load(directory / f'execution-{ident}.json')
    if current and current.get('plan_id') == ident and current.get('checkpoint_at', 0) >= (report or {}).get('checkpoint_at', 0):
        report = current
    if not report:
        return None
    plan = load(directory / f'plan-{ident}.json') or {}
    tasks = {t['hash']: t for t in plan.get('tasks', [])}
    files = {f['path']: f for f in plan.get('files', [])}
    removed = [{**tasks.get(h, {'hash': h, 'name': '旧记录未保存任务名称', 'sites': []}),
                'downloader': 'Transmission' if h.startswith('tr:') else 'qBittorrent'} for h in report.get('removed_tasks', [])]
    deleted = [{'path': path, 'size': files.get(path, {}).get('size')} for path in report.get('deleted_files', [])]
    known = all(f['size'] is not None for f in deleted)
    reclaim_known = all(all(k in files.get(f['path'], {}) for k in ('allocated', 'nlink', 'dev', 'ino')) for f in deleted)
    removed_ids, deleted_paths = set(report.get('removed_tasks', [])), set(report.get('deleted_files', []))
    return {'summary': summary(report, running), 'removed_tasks': removed, 'deleted_files': deleted,
            'deleted_bytes': sum(f['size'] for f in deleted) if known else None,
            'estimated_reclaim': storage_estimate([files[f['path']] for f in deleted])['estimated_reclaim'] if reclaim_known else None,
            'removed_directories': report.get('removed_directories', []),
            'kept_directories': report.get('kept_directories', []), 'skipped': report.get('skipped', []),
            'reference_check': report.get('reference_check'), 'auto_sync': report.get('auto_sync'),
            'unresolved': [{'kind': op['kind'], 'items': op['pending']} for op in pending(report)],
            'pending_metadata': report.get('pending_metadata', []), 'reconciliation': report.get('reconciliation'),
            'recovery_paths': report.get('recovery_paths', {}),
            'planned': {key: len(plan[key]) if key in plan else None for key in ('tasks', 'files', 'directories')},
            'space': space_summary(report), 'verification': report.get('verification'),
            'not_completed': {
                'tasks': [t for t in plan.get('tasks', []) if t['hash'] not in removed_ids],
                'files': [f['path'] for f in plan.get('files', []) if f['path'] not in deleted_paths]},
            'planned_reclaim': plan.get('stats', {}).get('estimated_reclaim'),
            'raw': report}


def totals_entry(value):
    row = value['summary']
    return {**{k: row[k] for k in ('removed_tasks', 'deleted_files', 'removed_directories')},
            'estimated_reclaim': value['estimated_reclaim'] or 0,
            'unknown_space_records': int(value['estimated_reclaim'] is None)}


def _totals_signature(directory, current=None, running=False):
    parts = []
    for pattern in ('execution-*.json', 'plan-*.json'):
        for p in sorted(directory.glob(pattern)):
            try:
                st = p.stat()
                parts.append(f'{p.name}:{st.st_mtime_ns}:{st.st_size}')
            except OSError:
                continue
    arch = directory / 'history-archived-totals.json'
    if arch.is_file():
        try:
            st = arch.stat()
            parts.append(f'arch:{st.st_mtime_ns}:{st.st_size}')
        except OSError:
            pass
    if current:
        parts.append(
            f"cur:{current.get('plan_id')}:{current.get('checkpoint_at')}:"
            f"{current.get('status')}:{len(current.get('removed_tasks', (())))}:"
            f"{len(current.get('deleted_files', (())))}"
        )
    parts.append(f'run:{int(bool(running))}')
    return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()


def totals(directory, current=None, running=False):
    sig = _totals_signature(directory, current, running)
    dir_key = str(directory)
    with _TOTALS_LOCK:
        cached = _TOTALS_MEM_CACHE.get(dir_key)
        if cached and cached[0] == sig:
            return dict(cached[1])
    disk_cache = directory / 'history-totals-cache.json'
    if not running:
        disk_obj = load(disk_cache)
        if disk_obj and disk_obj.get('sig') == sig and isinstance(disk_obj.get('totals'), dict):
            result = dict(disk_obj['totals'])
            with _TOTALS_LOCK:
                _TOTALS_MEM_CACHE[dir_key] = (sig, result)
            return dict(result)
    entries = dict(load(directory / 'history-archived-totals.json') or {})
    for row in records(directory, current, running):
        value = detail(directory, row['id'], current, running)
        if value:
            entries[row['id']] = totals_entry(value)
    result = {key: sum(entry.get(key, 0) for entry in entries.values()) for key in
              ('removed_tasks', 'deleted_files', 'removed_directories', 'estimated_reclaim', 'unknown_space_records')}
    with _TOTALS_LOCK:
        _TOTALS_MEM_CACHE[dir_key] = (sig, result)
    if not running:
        try:
            tmp = disk_cache.with_suffix('.tmp')
            tmp.write_text(json.dumps({'sig': sig, 'totals': result}), encoding='utf-8')
            tmp.replace(disk_cache)
        except OSError:
            pass
    return dict(result)
