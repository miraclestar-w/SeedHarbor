"""Generated deletion checks use real files only inside a new temp directory per case."""
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from hypothesis import given, settings, strategies as st, HealthCheck
import pytest

# native_worker is a stateless adapter. Every generated example owns a fresh
# TemporaryDirectory; no filesystem state is shared between examples.

@settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.integers(1, 8), st.integers(0, 3), st.binary(min_size=1, max_size=8192), st.data())
def test_hardlink_batch_preserves_every_unselected_alias(native_worker, count, outside, content, data):
    with tempfile.TemporaryDirectory(prefix='seedharbor-links-') as directory:
        root = Path(directory).resolve()
        paths = [root / f'file-{i}' for i in range(count + outside)]
        paths[0].write_bytes(content)
        for path in paths[1:]:
            os.link(paths[0], path)
        selected = data.draw(st.sets(st.integers(0, count - 1), min_size=1))
        scan_root = native_worker.validate(str(root))
        rows = native_worker.scan([scan_root], [])['files']
        chosen = [row for row in rows if int(Path(row['path']).name.removeprefix('file-')) in selected]
        response = native_worker.dispatch({'op': 'delete', 'roots': [scan_root], 'files': chosen})
        assert len(response['results']) == len(chosen) and all(r['ok'] for r in response['results'])
        for i, path in enumerate(paths):
            if i in selected:
                assert not path.exists()
            else:
                assert path.read_bytes() == content
                assert path.stat().st_nlink == count + outside - len(selected)


@settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.sampled_from(['dev', 'ino', 'size', 'mtime_ns', 'ctime_ns', 'mode', 'nlink']),
       st.integers(1, 1000000), st.binary(min_size=1, max_size=4096))
def test_changed_identity_always_blocks_unlink(native_worker, field, difference, content):
    with tempfile.TemporaryDirectory(prefix='seedharbor-identity-') as directory:
        root = Path(directory).resolve()
        path = root / 'file'
        path.write_bytes(content)
        scan_root = native_worker.validate(str(root))
        row, = native_worker.scan([scan_root], [])['files']
        row[field] += difference
        with pytest.raises(ValueError):
            native_worker.checked_file(row, [scan_root], [], remove=True)
        assert path.read_bytes() == content


@pytest.mark.skipif(os.name == 'nt', reason='POSIX namespace race; Windows uses pinned handles')
def test_counterexample_concurrent_leaf_replacement_must_survive():
    from qbclean import remote
    with tempfile.TemporaryDirectory(prefix='seedharbor-namespace-') as directory:
        root = Path(directory).resolve()
        victim, replacement = root / 'victim', root / 'replacement'
        victim.write_bytes(b'approved')
        replacement.write_bytes(b'unapproved concurrent replacement')
        approved = remote.record(str(victim), victim.stat())
        original, raced = remote.os.stat, False
        def stat_then_replace(path, *args, **kwargs):
            nonlocal raced
            result = original(path, *args, **kwargs)
            if path == 'victim' and kwargs.get('dir_fd') is not None and not raced:
                raced = True
                replacement.replace(victim)
            return result
        with patch.object(remote.os, 'stat', stat_then_replace):
            with pytest.raises(ValueError):
                remote.checked_file(approved, [str(root)], [], remove=True)
        assert raced
        assert victim.exists(), 'unapproved replacement was removed after the identity check'
