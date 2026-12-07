"""Local directory observations. Recording a path never expands the scan scope."""
import hashlib
import json

from .downloaders import source_manifest
from .engine import mapped, norm, root_paths, under
from .paths import normalize


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:24]


def nas_identity(connection):
    return digest([connection.ssh_host.strip().lower(), connection.ssh_port])


def observations(snapshot, connection):
    if not snapshot or snapshot.get('demo') or snapshot.get('needs_refresh'):
        return {}
    sources = snapshot.get('sources', source_manifest(connection))
    nas = nas_identity(connection)
    result = {}
    for task in snapshot.get('torrents', []):
        client = task.get('client_id', 'transmission' if task['hash'].startswith('tr:') else 'qb')
        source = digest([client, sources.get(client)])
        for field in ('save_path', 'download_path'):
            try:
                path = normalize(task.get(field, ''), fold=False)
            except ValueError:
                continue
            key = digest([nas, source, path])
            row = result.setdefault(key, {'id': key, 'nas': nas, 'source': source,
                                         'client': client, 'path': path, 'roles': set(), 'hashes': set()})
            row['roles'].add(field)
            row['hashes'].add(task['hash'])
    return result


def record(ledger, snapshot, connection):
    updated = dict(ledger)
    now = (snapshot or {}).get('captured_at', 0)
    for key, row in observations(snapshot, connection).items():
        old = ledger.get(key, {})
        updated[key] = {k: v for k, v in row.items() if k not in ('roles', 'hashes')}
        updated[key].update(first_seen=min(old.get('first_seen', now), now),
                            last_seen=max(old.get('last_seen', now), now),
                            roles=sorted(set(old.get('roles', [])) | row['roles']))
    return updated


def view(ledger, snapshot, connection, policy):
    current = observations(snapshot, connection)
    sources = {digest([client, source]) for client, source in source_manifest(connection).items()}
    roots = root_paths(snapshot or {'torrents': []}, policy)
    grouped = {}
    for key, row in ledger.items():
        if row['nas'] != nas_identity(connection):
            continue
        path = mapped(row['path'], policy)
        item = grouped.setdefault(path, {'id': digest([nas_identity(connection), path]), 'path': path,
                    'first_seen': row['first_seen'], 'last_seen': row['last_seen'], 'clients': set(),
                    'roles': set(), 'source_paths': set(), 'hashes': set(), 'previous_source': False})
        item['first_seen'] = min(item['first_seen'], row['first_seen'])
        item['last_seen'] = max(item['last_seen'], row['last_seen'])
        item['clients'].add(row['client'])
        item['roles'].update(row['roles'])
        item['source_paths'].add(row['path'])
        item['hashes'].update(current.get(key, {}).get('hashes', set()))
        item['previous_source'] |= row['source'] not in sources
    result = []
    for item in grouped.values():
        count = len(item.pop('hashes'))
        item.update(task_count=count, status='unverified' if (snapshot or {}).get('needs_refresh') else 'current' if count else 'historical',
                    excluded=any(under(item['path'], e) for e in policy.exclude_paths),
                    in_scope=any(under(item['path'], r) for r in roots)
                    and not any(under(item['path'], e) for e in policy.exclude_paths))
        for field in ('clients', 'roles', 'source_paths'):
            item[field] = sorted(item[field])
        result.append(item)
    return sorted(result, key=lambda r: (r['status'] != 'historical', -r['last_seen'], r['path']))


def forget(ledger, ident, snapshot, connection, policy):
    row = next((r for r in view(ledger, snapshot, connection, policy) if r['id'] == ident), None)
    if row is None:
        raise ValueError('目录记录已不存在')
    if row['task_count']:
        raise ValueError('当前任务仍使用此目录，不能移除台账记录；可在扫描范围中排除')
    if row['status'] == 'unverified':
        raise ValueError('请先同步下载器，确认目录的当前引用情况')
    return {key: value for key, value in ledger.items()
            if value['nas'] != nas_identity(connection) or mapped(value['path'], policy) != row['path']}
