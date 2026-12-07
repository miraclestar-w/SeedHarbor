"""Cached, additive directory occupancy. No remote IO and no deletion authority."""
from collections import defaultdict
import posixpath

from .paths import normalize, within


def parent_path(path):
    parent = posixpath.dirname(path.rstrip('/'))
    return normalize(parent + '/' if parent.endswith(':') else parent)


class DiskTree:
    def __init__(self, view):
        self.nodes = {}
        self.scanned = bool(view and view.get('disk_scanned'))
        self.checked_at = (view or {}).get('cache', {}).get('disk_scanned_at')
        self.errors = len((view or {}).get('disk_errors', []))
        self.pending = len((view or {}).get('cache', {}).get('disk_scope_pending', []))
        self.complete = bool((view or {}).get('files_complete'))
        self._node('', '全部扫描目录', None)
        roots = sorted((view or {}).get('roots', []), key=lambda p: (len(p), p))
        self.roots = []
        for root in roots:
            root = normalize(root)
            if not any(within(root, r) for r in self.roots):
                self.roots.append(root)
                self._node(root, root, '')
        groups = defaultdict(list)
        rows = {normalize(f['path']): f for f in (view or {}).get('disk_files', []) if f.get('kind') == 'file'}
        for path, row in sorted(rows.items()):
            root = next((r for r in self.roots if within(path, r) and path != r), None)
            if root is None:
                continue
            parent = parent_path(path)
            chain = []
            while parent not in self.nodes:
                chain.append(parent)
                parent = parent_path(parent)
            for directory in reversed(chain):
                self._node(directory, posixpath.basename(directory), parent)
                parent = directory
            node = self._node(path, posixpath.basename(path), parent, directory=False)
            node.update(size=max(0, row.get('size', 0)), file_count=1,
                        actual_allocated=max(0, row.get('allocated', row.get('size', 0))),
                        refs=sorted(set(row.get('refs', []))), nlink=row.get('nlink', 1))
            key = (row['dev'], row['ino']) if row.get('dev') is not None and row.get('ino') else ('path', path)
            groups[key].append(node)
        for entries in groups.values():
            owner = entries[0]  # Stable path order; one visible owner for each inode.
            refs = sorted({h for entry in entries for h in entry['refs']})
            category = 'reused' if len(refs) > 1 else 'seeded' if refs else 'unlinked' if self.complete else 'unknown'
            amount = max(e['actual_allocated'] for e in entries)
            for entry in entries:
                entry.update(category=category, refs=refs, counted_at=owner['path'],
                             known_links=len(entries), allocated=amount if entry is owner else 0)
                entry['usage'][category] = entry['allocated']
        # Children precede parents. No recursion limit for deeply nested paths.
        for path in sorted(self.nodes, key=lambda p: len(p), reverse=True):
            node = self.nodes[path]
            if node['parent'] is not None:
                parent = self.nodes[node['parent']]
                for key in ('allocated', 'size', 'file_count'):
                    parent[key] += node[key]
                for kind, amount in node['usage'].items():
                    parent['usage'][kind] += amount
        for node in self.nodes.values():
            node['children'].sort(key=lambda p: (-self.nodes[p]['allocated'], self.nodes[p]['name'].casefold(), p))
            node['positive_count'] = sum(self.nodes[p]['allocated'] > 0 for p in node['children'])

    def _node(self, path, name, parent, directory=True):
        value = {'path': path, 'name': name, 'parent': parent, 'directory': directory,
                 'allocated': 0, 'size': 0, 'file_count': 0, 'children': [],
                 'usage': {'reused': 0, 'seeded': 0, 'unlinked': 0, 'unknown': 0}}
        self.nodes[path] = value
        if parent is not None:
            self.nodes[parent]['children'].append(path)
        return value

    def public(self, node):
        return {**{k: v for k, v in node.items() if k not in ('children', 'positive_count')}, 'child_count': len(node['children'])}

    def browse(self, path='', query='', offset=0, limit=100):
        path = normalize(path) if path else ''
        if path not in self.nodes:
            raise ValueError('此目录不在当前磁盘缓存中，请返回全部目录。')
        node = self.nodes[path]
        children = [self.nodes[p] for p in node['children']]
        query = query.casefold()
        matches = [n for n in children if query in n['name'].casefold()] if query else children
        offset = min(offset, max(0, (len(matches)-1)//limit)*limit)
        positive = children[:node['positive_count']]
        tiles = [self.public(n) for n in positive[:300]]
        preview_budget = 900
        per_directory = min(300, max(24, preview_budget // max(1, len(tiles))))
        for tile in tiles:
            directory = self.nodes[tile['path']]
            if directory['positive_count'] and preview_budget > 0:
                count = min(per_directory, preview_budget, directory['positive_count'])
                tile['preview'] = [self.public(self.nodes[p]) for p in directory['children'][:count]]
                preview_budget -= count
                remaining = directory['positive_count'] - count
                if remaining:
                    tile['preview'].append({'path': None, 'name': f'其余 {remaining} 项', 'aggregate': True,
                        'browse_path': tile['path'], 'offset': count,
                        'allocated': tile['allocated'] - sum(n['allocated'] for n in tile['preview']),
                        'usage': {k: tile['usage'][k] - sum(n['usage'][k] for n in tile['preview']) for k in node['usage']}})
        if len(positive) > 300:
            tiles.append({'path': None, 'name': f'其余 {len(positive)-300} 项', 'aggregate': True,
                          'browse_path': path, 'offset': 300,
                          'allocated': node['allocated'] - sum(n['allocated'] for n in tiles),
                          'usage': {k: node['usage'][k] - sum(n['usage'][k] for n in tiles) for k in node['usage']}})
        crumbs, current = [], node
        while current is not None:
            crumbs.append({'path': current['path'], 'name': current['name']})
            current = self.nodes.get(current['parent'])
        return {'node': self.public(node), 'breadcrumbs': list(reversed(crumbs)), 'roots': self.roots,
                'tiles': tiles, 'items': [self.public(n) for n in matches[offset:offset + limit]],
                'total': len(matches), 'offset': offset, 'limit': limit, 'scanned': self.scanned,
                'checked_at': self.checked_at, 'errors': self.errors, 'pending': self.pending,
                'references_complete': self.complete}
