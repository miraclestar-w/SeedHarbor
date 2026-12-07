import hashlib
import os
from pathlib import Path
import pytest
from qbclean.remote import checked_file, dispatch, record, scan, torrent_hashes


@pytest.fixture
def root(tmp_path):
    return tmp_path.resolve()


def make_file(root, name="film.mkv"):
    path = root / name
    path.write_bytes(b"test content")
    return path, record(str(path), path.lstat())


def test_delete_only_approved_file(root):
    chosen, item = make_file(root)
    kept, _ = make_file(root, "keep.txt")
    checked_file(item, [str(root)], [], remove=True)
    assert not chosen.exists() and kept.exists() and root.exists()


def test_changed_file_refused(root):
    path, item = make_file(root)
    path.write_bytes(b"new and much larger")
    with pytest.raises(ValueError, match="变化"):
        checked_file(item, [str(root)], [], remove=True)
    assert path.exists()


def test_symlink_ancestor_refused(root):
    actual = root / "actual"
    actual.mkdir()
    path, item = make_file(actual)
    link = root / "link"
    link.symlink_to(actual, target_is_directory=True)
    item["path"] = str(link / path.name)
    with pytest.raises(OSError):
        checked_file(item, [str(root)], [], remove=True)
    assert path.exists()


def test_symlink_file_refused(root):
    path, item = make_file(root)
    link = root / "alias"
    link.symlink_to(path)
    item["path"] = str(link)
    with pytest.raises(ValueError, match="普通文件"):
        checked_file(item, [str(root)], [], remove=True)
    assert path.exists()


def test_scope_and_backup_exclusions(root):
    path, item = make_file(root)
    with pytest.raises(ValueError):
        checked_file(item, [str(root / "other")], [], remove=True)
    with pytest.raises(ValueError):
        checked_file(item, [str(root)], [str(path)], remove=True)
    backup = root / "BT_backup"
    backup.mkdir()
    b, item = make_file(backup, "active.torrent")
    with pytest.raises(ValueError):
        checked_file(item, [str(root)], [], remove=True)
    assert b.exists()


def test_scan_does_not_follow_symlink(root):
    make_file(root)
    (root / "loop").symlink_to(root, target_is_directory=True)
    result = scan([str(root)], [])
    assert len(result["files"]) == 1 and str(root / "loop") in result["skipped"]


def test_bencoded_info_hash_uses_original_bytes(root):
    info = b"d6:lengthi5e4:name5:helloe"
    p = root / "x.torrent"
    p.write_bytes(b"d4:info" + info + b"e")
    hashes = torrent_hashes(str(p))
    assert hashes["torrent_hash_v1"] == hashlib.sha1(info).hexdigest()
    assert hashes["torrent_hash_v2"] == hashlib.sha256(info).hexdigest()


def test_bad_torrent_still_listed_for_review(root):
    p, _ = make_file(root, "bad.torrent")
    f = scan([str(root)], [])["files"][0]
    assert f["torrent_error"] and f["kind"] == "file"


def test_no_recursive_delete_or_traversal(root):
    with pytest.raises(ValueError):
        dispatch({"op": "delete", "roots": ["/"], "files": []})
    _, item = make_file(root)
    item["path"] = str(root) + "/../important"
    with pytest.raises(ValueError):
        checked_file(item, [str(root)], [], remove=True)


def test_deleting_multiple_links_tolerates_only_own_inode_changes(root):
    first, item = make_file(root)
    second = root / "second.mkv"
    os.link(first, second)
    items = [record(str(p), p.lstat()) for p in (first, second)]
    r = dispatch({"op": "delete", "roots": [str(root)], "files": items})
    assert len(r["results"]) == 2 and all(x["ok"] for x in r["results"])
    assert not first.exists() and not second.exists()


def test_delete_stops_on_first_changed_file(root):
    first, a = make_file(root)
    second, b = make_file(root, "second.mkv")
    first.write_bytes(b"changed!")
    r = dispatch({"op": "delete", "roots": [str(root)], "files": [a, b]})
    assert len(r["results"]) == 1 and not r["results"][0]["ok"]
    assert second.exists()
