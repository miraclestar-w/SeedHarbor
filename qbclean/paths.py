"""Remote path syntax, independent of the OS hosting the web application."""
import ntpath
import posixpath
import re
from bisect import bisect_left, bisect_right

DRIVE = re.compile(r'^[A-Za-z]:')
UNC = re.compile(r'^//[^/]+/[^/]+')
RESERVED = re.compile(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', re.I)


def windows(path):
    if not isinstance(path, str):
        return False
    # Most inventories contain POSIX paths. Avoid regex work for every root
    # comparison while still recognizing UNC paths before treating '/' as POSIX.
    if path.startswith('/'):
        return path.startswith('//') and bool(UNC.match(path))
    return path.startswith('\\\\') or bool(DRIVE.match(path))


def normalize(path, *, fold=True):
    if not isinstance(path, str) or not path or '\x00' in path:
        raise ValueError('请填写绝对目录路径')
    if windows(path):
        path = path.replace('\\', '/')
        if path.startswith(('//?/', '//./')):
            raise ValueError('不支持 Windows 设备路径，请使用盘符或 UNC 共享路径')
        drive, tail = ntpath.splitdrive(path)
        if not drive or tail and not tail.startswith('/') or ':' in tail:
            raise ValueError('Windows 路径必须带盘符或完整的 UNC 共享名，不支持数据流')
        if drive.startswith('//') and (len(drive[2:].split('/')) != 2 or not all(drive[2:].split('/'))):
            raise ValueError('UNC 路径必须包含服务器和共享名')
        if not drive.startswith('//') and not tail.startswith('/'):
            raise ValueError('不支持相对盘符路径，例如 D:downloads')
        parts = tail.split('/')
        if any(p == '..' or p.endswith((' ', '.')) and p != '.' or any(c in p for c in '<>"|?*') or RESERVED.match(p) for p in parts if p):
            raise ValueError('Windows 路径包含上级跳转、设备名或不明确的文件名')
        value = drive + '/' + '/'.join(p for p in parts if p and p != '.')
        value = value.rstrip('/') if value[len(drive)+1:] else drive+'/'
        return value.lower() if fold else value
    if not path.startswith('/') or '..' in path.split('/'):
        raise ValueError('文件路径必须是无上级跳转的绝对路径')
    return posixpath.normpath(path)


def within(path, root):
    # Inputs from snapshots are canonical; normalize case for pasted paths too.
    win = windows(path)
    if win != windows(root):
        return False
    if win:
        path, root = normalize(path), normalize(root)
    return path == root or path.startswith(root.rstrip('/') + '/')


class PathIndex:
    """Component-prefix index scoped to one snapshot; no filesystem access."""

    @staticmethod
    def key(path):
        path = normalize(path)
        return str(int(windows(path))) + ':' + path.rstrip('/') + '/'

    def __init__(self, paths):
        self.keys = sorted({self.key(path) for path in paths})
        self.roots = []
        for key in self.keys:
            if not self.roots or not key.startswith(self.roots[-1]):
                self.roots.append(key)

    def covers(self, path):
        if not self.roots:
            return False
        key = self.key(path)
        index = bisect_right(self.roots, key) - 1
        return index >= 0 and key.startswith(self.roots[index])

    def has_descendant(self, path):
        if not self.keys:
            return False
        key = self.key(path)
        index = bisect_left(self.keys, key)
        return index < len(self.keys) and self.keys[index].startswith(key)


def is_root(path):
    value = normalize(path)
    if windows(value):
        return ntpath.splitdrive(value)[1] == '/'
    return value == '/'


def relative(name, base):
    if not isinstance(name, str) or not name or '\x00' in name:
        raise ValueError('非法文件名')
    if windows(base):
        name = name.replace('\\', '/')
    if name.startswith('/') or ntpath.splitdrive(name)[0] or '..' in name.split('/'):
        raise ValueError('文件名不能包含绝对路径或上级跳转')
    return name


def mapped(path, mappings):
    if not mappings:
        return normalize(path)
    raw = normalize(path, fold=False)
    for entry in sorted(mappings, key=lambda m: len(m.get('from', '')), reverse=True):
        source, target = normalize(entry['from'], fold=False), normalize(entry['to'], fold=False)
        if within(raw, source):
            # Match the prefix by components, preserving filename case when a
            # Windows source is mapped to a case-sensitive Linux destination.
            suffix = '/'.join(raw.split('/')[len(source.rstrip('/').split('/')):])
            return normalize(target.rstrip('/') + '/' + suffix if suffix else target)
    return normalize(raw)
