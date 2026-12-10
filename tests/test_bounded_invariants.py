"""Exhaustive proofs in explicit finite domains, not a whole-program proof."""
import itertools

from qbclean.cross_seed import reference_groups
from qbclean.engine import storage_estimate
from qbclean.paths import PathIndex, within


def subsets(values):
    return (set(v for i, v in enumerate(values) if mask & (1 << i)) for mask in range(1 << len(values)))


def test_exhaustive_four_task_graphs_equal_transitive_closure():
    tasks = ['a', 'b', 'c', 'd']
    edges = list(itertools.combinations(tasks, 2))
    for selected_edges in subsets(edges):  # All 64 undirected graphs on 4 tasks.
        refs = {str(i): set(edge) for i, edge in enumerate(selected_edges)}
        result = reference_groups({'torrents': [{'hash': h} for h in tasks]}, refs, [])
        reach = {(h, h) for h in tasks} | {pair for edge in selected_edges for pair in (edge, edge[::-1])}
        for middle in tasks:
            reach |= {(a, b) for a in tasks for b in tasks if (a, middle) in reach and (middle, b) in reach}
        actual = {frozenset(g['hashes']) for g in result['groups']}
        assert actual == {frozenset(b for a, b in reach if a == h) for h in tasks}
        for retained in subsets(tasks):  # All 16 keep choices for each graph.
            removable = set().union(*(g for g in actual if not g & retained))
            assert not removable & retained
            assert not any(a in removable and b not in removable for a, b in selected_edges)


def test_exhaustive_prefix_index_with_punctuation_and_platform_boundaries():
    roots = ['/x', '/x-', '/x.', '/x/a', '/x/a.b', '/x/z', 'D:/x', 'd:/x/a', '//nas/share/x', '/']
    queries = [*roots, '/x0', '/x/a/b', '/x.b/c', 'D:/X/A/Z', '//nas/share/x/a', '/else']
    for chosen in subsets(roots):  # 1,024 sets x 16 queries, including overlapping roots.
        index = PathIndex(chosen)
        for path in queries:
            assert index.covers(path) == any(within(path, root) for root in chosen)
            assert index.has_descendant(path) == any(within(root, path) for root in chosen)


def test_exhaustive_hardlink_reclaim_partition_and_duplicate_invariance():
    # 1..3 distinct aliases, 0..3 blocks per observation, nlink 1..4,
    # both orderings and a duplicate batch: 336 metadata combinations.
    for count in range(1, 4):
        for amounts in itertools.product(range(4), repeat=count):
            for links in range(1, 5):
                rows = [dict(path=f'/data/{i}', dev=1, ino=0, allocated=amount,
                             size=amount, nlink=links) for i, amount in enumerate(amounts)]
                expected = {'estimated_reclaim': max(amounts) if links <= count else 0,
                            'retained_by_hardlinks': max(amounts) if links > count else 0,
                            'logical_deleted': sum(amounts)}
                for batch in (rows, rows[::-1], rows + rows):
                    assert storage_estimate(batch) == expected


def test_bounded_leaf_namespace_protocol_never_deletes_a_replacement():
    # Explicit model boundary: atomic namespace operations, at most 3 external
    # changes to the PUBLIC name, no writes through handles or private tampering.
    # Real implementations are exercised separately by test_posix_staging.py.
    # State: phase, public entry, pinned identity, private entry, deleted identity,
    # active guard, external changes used. 1 is approved; 2 and 3 never are.
    initial = (0, 1, None, None, None, False, 0)
    pending, seen = [initial], set()
    while pending:
        state = pending.pop()
        if state in seen:
            continue
        seen.add(state)
        phase, public, pinned, private, deleted, guarded, changes = state
        assert deleted in (None, 1)
        if private is not None:
            assert guarded  # A crash here cannot be classified as missing/deleted.
        if phase == 7:
            continue
        if changes < 3:
            pending.extend((phase, p, pinned, private, deleted, guarded, changes + 1)
                           for p in (None, 1, 2, 3))
        if phase == 0:  # Pin and reject identity changes before any move.
            next_state = (1, public, public, None, None, False, changes) if public == 1 else (7, *state[1:])
        elif phase == 1:
            next_state = (2, public, pinned, private, deleted, True, changes)
        elif phase == 2:  # Atomic rename into the owned namespace.
            next_state = (3, None, pinned, public, deleted, True, changes)
        elif phase == 3:
            next_state = (4 if private == pinned else 5, *state[1:])
        elif phase == 4:
            next_state = (6, public, pinned, None, private, True, changes)
        elif phase == 5:  # Restore only if the public name is vacant.
            next_state = ((6, private, pinned, None, deleted, True, changes) if public is None
                          else (7, *state[1:]))
        else:
            next_state = (7, public, pinned, None, deleted, False, changes)
        pending.append(next_state)
    assert len(seen) > 100
