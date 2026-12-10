"""Shared physical-allocation accounting; estimates never authorize deletion."""
from dataclasses import dataclass, field


def file_key(row):
    if row.get('dev') is not None and row.get('ino') is not None:
        return ('inode', row['dev'], row['ino'])
    return ('path', row['path'])


@dataclass
class Allocation:
    paths: dict = field(default_factory=dict)
    allocated: int = 0
    nlink: int = 1

    def add(self, row):
        path = row['path']
        self.paths[path] = max(self.paths.get(path, 0), row.get('size', 0))
        self.allocated = max(self.allocated, row.get('allocated', row.get('size', 0)))
        self.nlink = max(self.nlink, row.get('nlink', 1))

    def stats(self):
        reclaimable = self.nlink <= len(self.paths)
        return {'estimated_reclaim': self.allocated if reclaimable else 0,
                'retained_by_hardlinks': 0 if reclaimable else self.allocated,
                'logical_deleted': sum(self.paths.values())}


def allocations(files):
    groups = {}
    for row in files:
        key = file_key(row)
        if key not in groups:
            groups[key] = Allocation()
        groups[key].add(row)
    return groups
