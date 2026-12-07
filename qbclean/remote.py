"""This stdlib-only program is sent over SSH. Inputs arrive on stdin as JSON."""
import json
import errno
import hashlib
import os
import stat
import sys
import time

PROTECTED = {"BT_backup", "@Recycle", "#recycle", ".snapshot", ".snapshots", "@eaDir"}
SYSTEM_FILES = {"qBittorrent.conf", "qBittorrent-data.conf", "qBittorrent.ini"}
MAX_FILES = 300000


def torrent_hashes(path):
    """Hash the original bencoded info slice, without re-encoding its contents."""
    if os.path.getsize(path) > 32 * 1024 * 1024:
        return {"torrent_error": "种子文件超过解析上限"}
    with open(path, "rb") as f:
        blob = f.read(32 * 1024 * 1024 + 1)
    def skip(i, depth=0):
        if depth > 80 or i >= len(blob):
            raise ValueError("bencode 格式错误")
        c = blob[i:i + 1]
        if c == b"i":
            j = blob.index(b"e", i + 1)
            int(blob[i + 1:j])
            return j + 1
        if c in (b"l", b"d"):
            i += 1
            while blob[i:i + 1] != b"e":
                i = skip(i, depth + 1)
            return i + 1
        j = blob.index(b":", i)
        n = int(blob[i:j])
        end = j + 1 + n
        if n < 0 or end > len(blob):
            raise ValueError("bencode 字符串长度错误")
        return end
    try:
        if not blob.startswith(b"d"):
            raise ValueError("根节点不是字典")
        i, info = 1, None
        while blob[i:i + 1] != b"e":
            start = i
            i = skip(i)
            key = blob[start:i]
            value_start = i
            i = skip(i)
            if key == b"4:info":
                if info is not None:
                    raise ValueError("重复的 info")
                info = blob[value_start:i]
        if not info or not info.startswith(b"d") or i + 1 != len(blob):
            raise ValueError("缺少有效 info")
        return {"torrent_hash_v1": hashlib.sha1(info).hexdigest(), "torrent_hash_v2": hashlib.sha256(info).hexdigest()}
    except (ValueError, IndexError, RecursionError):
        return {"torrent_error": "种子文件格式无法识别，需人工确认"}


def within(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def validate(path):
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path or ".." in path.split("/"):
        raise ValueError("路径不合法")
    return os.path.normpath(path)


def protected(path, excludes):
    return (bool(set(path.split("/")) & PROTECTED) or os.path.basename(path) in SYSTEM_FILES
            or path.endswith((".parts", ".resume")) or any(within(path, x) for x in excludes))


def record(path, st):
    return {"path": path, "size": st.st_size, "allocated": st.st_blocks * 512,
            "dev": st.st_dev, "ino": st.st_ino, "nlink": st.st_nlink,
            "mtime_ns": st.st_mtime_ns, "ctime_ns": st.st_ctime_ns, "mode": st.st_mode,
            "kind": "file" if stat.S_ISREG(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode) else "directory" if stat.S_ISDIR(st.st_mode) else "special"}


def stat_signature(item):
    fields = ('size', 'allocated', 'dev', 'ino', 'nlink', 'mtime_ns', 'ctime_ns', 'mode', 'kind')
    return hashlib.sha256(json.dumps([item.get(k) for k in fields], separators=(',', ':')).encode()).hexdigest()


def resolve_references(paths):
    """Read only qB-referenced metadata, including inside excluded directories.

    A missing path cannot currently use an existing deletion candidate. Permission
    errors, loops and non-file targets are unknown, never treated as missing.
    No file contents are opened and excluded directories are never enumerated.
    """
    results, parents = [], {}
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            parent = os.path.dirname(path)
            # Within ONE check, resolve each shared parent only once. This avoids
            # repeatedly statting every ancestor for every torrent/partial alias.
            # Never carry these metadata results into the next deletion batch.
            if parent not in parents:
                try:
                    parents[parent] = os.path.realpath(parent, strict=True)
                except OSError as exc:
                    parents[parent] = exc
            if isinstance(parents[parent], OSError):
                raise parents[parent]
            target = os.path.join(parents[parent], os.path.basename(path))
            current = os.stat(target, follow_symlinks=False)
            if stat.S_ISLNK(current.st_mode):
                target = os.path.realpath(path, strict=True)
                current = os.stat(target, follow_symlinks=False)
            if not stat.S_ISREG(current.st_mode):
                raise ValueError('目标不是普通文件或在核对期间发生变化')
            results.append({'path': path, 'status': 'file', 'target': target})
        except FileNotFoundError:
            results.append({'path': path, 'status': 'missing'})
        except (OSError, ValueError) as exc:
            results.append({'path': path, 'status': 'error',
                            'reason': str(exc) if isinstance(exc, ValueError) else type(exc).__name__})
    return results


def check_retained_references(paths, files):
    """Recheck aliases immediately before each checked/deleted file batch."""
    requested = {validate(f['path']) for f in files}
    for item in resolve_references(paths):
        if item['status'] == 'error':
            raise ValueError('无法核对保留任务文件，已停止：' + item['path'] + '（' + item['reason'] + '）')
        if item.get('target') in requested:
            raise ValueError('文件仍被保留任务引用，已停止：' + item['target'] + ' ← ' + item['path'])


def scan(roots, excludes, known=None, known_dirs=None):
    roots = [validate(p) for p in roots]
    excludes = [validate(p) for p in excludes]
    if not roots or "/" in roots:
        raise ValueError("扫描范围不能为空或为系统根目录")
    files, errors, skipped, seen = [], [], [], set()
    reused = 0
    directories, seen_dirs = [], set()
    def result():
        value = {'files': files, 'errors': errors, 'skipped': skipped, 'roots': roots, 'excludes': excludes,
                 'directories': directories, 'directory_delta': known_dirs is not None,
                 'scanned_at': time.time(), 'sync_stats': {'reused': reused, 'updated': len(files), 'checked': len(seen)}}
        if known_dirs is not None:
            value['removed_directories'] = [p for p in known_dirs if p not in seen_dirs and not any(within(p, e['path']) for e in errors)]
        if known is not None:
            # Preserve the previous listing beneath unreadable paths, but errors block deletion.
            removed = [p for p in known if p not in seen and not any(within(p, e['path']) for e in errors)]
            value.update(delta=True, removed=removed)
            value['sync_stats']['removed'] = len(removed)
        return value
    for root in roots:
        if protected(root, excludes):
            skipped.append(root)
            continue
        if os.path.realpath(root) != root or not os.path.isdir(root):
            errors.append({"path": root, "reason": "目录不存在、是符号链接或在排除范围内"})
            continue
        def onerror(exc):
            errors.append({"path": exc.filename or root, "reason": type(exc).__name__})
        for base, dirs, names in os.walk(root, followlinks=False, onerror=onerror):
            try:
                item = record(base, os.lstat(base))
                if item['kind'] != 'directory':
                    raise OSError('目录已改变')
                if base not in seen_dirs and (known_dirs is None or known_dirs.get(base) != stat_signature(item)):
                    directories.append(item)
                seen_dirs.add(base)
            except OSError as exc:
                errors.append({'path': base, 'reason': type(exc).__name__})
                dirs[:] = []
                continue
            allowed_dirs = []
            for name in dirs:
                path = os.path.join(base, name)
                if protected(path, excludes) or os.path.islink(path):
                    skipped.append(path)
                else:
                    allowed_dirs.append(name)
            dirs[:] = allowed_dirs
            for name in names:
                path = os.path.join(base, name)
                if path in seen:
                    continue
                if len(seen) >= MAX_FILES:
                    errors.extend({'path': r, 'reason': '文件数量达到扫描上限，请缩小范围'} for r in roots)
                    return result()
                if protected(path, excludes):
                    skipped.append(path)
                    continue
                try:
                    item = record(path, os.lstat(path))
                    seen.add(path)
                    if known is not None and known.get(path) == stat_signature(item):
                        reused += 1
                        continue
                    if item["kind"] == "file" and path.lower().endswith(".torrent"):
                        item.update(torrent_hashes(path))
                    files.append(item)
                except OSError as exc:
                    errors.append({"path": path, "reason": type(exc).__name__})
    return result()


def open_parent(path):
    parts = validate(path).strip("/").split("/")
    if not parts or not parts[-1]:
        raise ValueError("禁止操作根目录")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, parts[-1]
    except Exception:
        os.close(fd)
        raise


def inspect_files(paths, roots, hard_excludes):
    """Stat only explicit downloader references and ancestors; never walk/read contents."""
    roots = [validate(p) for p in roots]
    hard_excludes = [validate(p) for p in hard_excludes]
    if not roots or '/' in roots:
        raise ValueError('请使用具体的下载目录')
    results, directories = [], {}
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            bases = [r for r in roots if path != r and within(path, r)]
            if not bases or protected(path, hard_excludes):
                raise ValueError('路径属于系统保护范围或不在任务下载目录内')
            parent, name = open_parent(path)
            try:
                item = record(path, os.stat(name, dir_fd=parent, follow_symlinks=False))
            finally:
                os.close(parent)
            if item['kind'] != 'file':
                raise ValueError('路径不是普通文件，不能纳入文件删除清单')
            results.append({'path': path, 'status': 'file', 'file': item})
            base = max(bases, key=len)
            ancestor = os.path.dirname(path)
            while ancestor != base:
                if ancestor not in directories:
                    directories[ancestor] = record(ancestor, os.lstat(ancestor))
                ancestor = os.path.dirname(ancestor)
        except FileNotFoundError:
            results.append({'path': path, 'status': 'missing'})
        except (OSError, ValueError) as exc:
            results.append({'path': path, 'status': 'error', 'reason': str(exc) if isinstance(exc, ValueError) else type(exc).__name__})
    return {'results': results, 'directories': list(directories.values())}


def checked_file(item, roots, excludes, remove=False, approved_paths=(), hard_excludes=()):
    path = validate(item["path"])
    if (not any(within(path, r) and path != r for r in roots) or protected(path, hard_excludes)
            or path not in approved_paths and protected(path, excludes)):
        raise ValueError("文件不在允许删除的扫描范围内")
    parent, name = open_parent(path)
    try:
        current = record(path, os.stat(name, dir_fd=parent, follow_symlinks=False))
        if current["kind"] != "file":
            raise ValueError("只允许删除普通文件")
        if any(current[k] != item.get(k) for k in ("dev", "ino", "size", "mtime_ns", "ctime_ns", "mode", "nlink")):
            raise ValueError("文件自预览后发生变化，已跳过")
        if remove:
            if current["nlink"] > 1:
                held = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
                try:
                    held_stat = os.fstat(held)
                    if (held_stat.st_dev, held_stat.st_ino) != (current["dev"], current["ino"]):
                        raise ValueError("文件替换，已停止")
                    os.unlink(name, dir_fd=parent)
                    after = os.fstat(held)
                    current["after_unlink"] = {"ctime_ns": after.st_ctime_ns, "nlink": after.st_nlink}
                finally:
                    os.close(held)
            else:
                os.unlink(name, dir_fd=parent)
        return current
    finally:
        os.close(parent)


def remove_empty_directory(item, roots, excludes, approved_paths=(), hard_excludes=()):
    path = validate(item['path'])
    if (path in roots or not any(within(path, r) for r in roots) or protected(path, hard_excludes)
            or path not in approved_paths and protected(path, excludes)):
        raise ValueError('禁止移除下载根目录、排除目录或范围外目录')
    parent, name = open_parent(path)
    try:
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino, current.st_mode) != (item.get('dev'), item.get('ino'), item.get('mode')):
            raise ValueError('目录已变化或为符号链接，已保留')
        # rmdir is atomic and fails if any file/directory remains. Never recurse.
        os.rmdir(name, dir_fd=parent)
    finally:
        os.close(parent)


def inspect_outcomes(paths):
    """Read explicit attempted paths only; never follow a newly introduced alias."""
    results = []
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            parent, name = open_parent(path)
            try:
                item = record(path, os.stat(name, dir_fd=parent, follow_symlinks=False))
            finally:
                os.close(parent)
            results.append({'path': path, 'status': 'present', 'file': item})
        except FileNotFoundError:
            results.append({'path': path, 'status': 'missing'})
        except (OSError, ValueError) as exc:
            results.append({'path': path, 'status': 'error', 'reason': type(exc).__name__})
    return {'results': results}


def filesystem_space(items, *, resample=False):
    """Read a few filesystem counters, never enumerate directories or file contents."""
    volumes, errors, seen = [], [], set()
    for item in items:
        device = item.get('dev')
        if device in seen:
            continue
        seen.add(device)
        fd = None
        path = item.get('path', '')
        try:
            path = validate(path)
            if not resample:
                # Find a stable directory on this filesystem so removal of the
                # selected file/empty parents does not destroy our sampling point.
                probe = os.path.dirname(path)
                while probe != '/':
                    parent = os.path.dirname(probe)
                    if os.stat(parent, follow_symlinks=False).st_dev != device:
                        break
                    probe = parent
                if os.stat(probe, follow_symlinks=False).st_dev == device:
                    path = probe
            if path == '/':
                fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
            else:
                parent, name = open_parent(path)
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                finally:
                    os.close(parent)
            st = os.fstat(fd)
            if st.st_dev != device or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise ValueError('文件系统身份发生变化')
            vfs = os.fstatvfs(fd)
            fsid = str(getattr(vfs, 'f_fsid', device))
            if resample and item.get('fsid') != fsid:
                raise ValueError('文件系统身份发生变化')
            unit = vfs.f_frsize or vfs.f_bsize
            volumes.append({'path': path, 'dev': device, 'fsid': fsid,
                            'total': vfs.f_blocks * unit, 'available': vfs.f_bavail * unit,
                            'free': vfs.f_bfree * unit, 'checked_at': time.time()})
        except (OSError, ValueError) as exc:
            errors.append({'path': path, 'dev': device, 'reason': str(exc)[:180]})
        finally:
            if fd is not None:
                os.close(fd)
    return {'volumes': volumes, 'errors': errors, 'checked_at': time.time()}


def capacity(paths):
    """One metadata/counter sample per filesystem; no walk or content reads."""
    rows, errors, devices = [], [], {}
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            parent, name = open_parent(path)
            try:
                st = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISDIR(st.st_mode):
                    raise ValueError('路径不是普通目录')
                devices.setdefault(st.st_dev, []).append(path)
                if len(devices[st.st_dev]) == 1:
                    rows.append({'path': path, 'dev': st.st_dev})
            finally:
                os.close(parent)
        except (OSError, ValueError) as exc:
            errors.append({'path': path, 'reason': str(exc)[:180]})
    result = filesystem_space(rows)
    for volume in result['volumes']:
        volume['directories'] = devices[volume['dev']]
    result['errors'].extend(errors)
    return result


def diagnose_directories(paths):
    results = []
    for raw in paths[:100]:
        try:
            path = validate(raw)
            parent, name = open_parent(path)
            try:
                st = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    status = 'link'
                elif not stat.S_ISDIR(st.st_mode):
                    status = 'not_directory'
                else:
                    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                    os.close(fd)
                    status = 'ok'
            finally:
                os.close(parent)
            results.append({'path': raw, 'status': status, 'writable_hint': status == 'ok' and os.access(path, os.W_OK | os.X_OK)})
        except FileNotFoundError:
            results.append({'path': raw, 'status': 'missing'})
        except PermissionError:
            results.append({'path': raw, 'status': 'permission'})
        except ValueError:
            results.append({'path': raw, 'status': 'invalid'})
        except OSError as exc:
            results.append({'path': raw, 'status': 'link' if exc.errno in (errno.ELOOP, errno.ENOTDIR) else 'error'})
    return {'results': results}


def dispatch(req):
    op = req.get("op")
    if op == 'diagnose':
        return diagnose_directories(req['paths'])
    if op == "probe":
        return {"python": sys.version.split()[0], "uid": os.getuid(), "hostname": os.uname().nodename, 'platform': sys.platform}
    if op == "space":
        return filesystem_space(req["volumes"], resample=True)
    if op == 'capacity':
        return capacity(req['paths'])
    if op == "scan":
        return scan(req["roots"], req.get("excludes", []), req.get('known'), req.get('known_dirs'))
    if op == 'resolve_refs':
        return {'results': resolve_references(req['paths'])}
    if op == 'inspect_files':
        return inspect_files(req['paths'], req['roots'], req.get('hard_excludes', []))
    if op == 'inspect_outcomes':
        return inspect_outcomes(req['paths'])
    if op == 'rmdir':
        roots = [validate(p) for p in req['roots']]
        if '/' in roots:
            raise ValueError('禁止操作系统根目录')
        excludes = [validate(p) for p in req.get('excludes', [])]
        approved_dirs = set(req.get('approved_directories', ()))
        hard_excludes = req.get('hard_excludes', ())
        results = []
        for item in req['directories']:
            try:
                remove_empty_directory(item, roots, excludes, approved_dirs, hard_excludes)
                results.append({'path': item['path'], 'ok': True})
            except (OSError, ValueError) as exc:
                results.append({'path': item.get('path', ''), 'ok': False, 'error': str(exc)})
        return {'results': results}
    if op in ("check", "delete"):
        roots = [validate(p) for p in req["roots"]]
        if "/" in roots:
            raise ValueError("禁止操作系统根目录")
        excludes = [validate(p) for p in req.get("excludes", [])]
        approved_paths = set(req.get('approved_paths', ()))
        hard_excludes = req.get('hard_excludes', ())
        check_retained_references(req.get('retained_paths', []), req['files'])
        results = []
        own_link_changes = {}
        for item in req["files"]:
            try:
                inode = (item.get("dev"), item.get("ino"))
                if op == "delete" and inode in own_link_changes:
                    item = {**item, **own_link_changes[inode]}
                # Each approved path is acted on individually; never recursively delete directories.
                current = checked_file(item, roots, excludes, remove=op == "delete",
                                       approved_paths=approved_paths, hard_excludes=hard_excludes)
                if current.get("after_unlink"):
                    own_link_changes[inode] = current["after_unlink"]
                results.append({"path": item["path"], "ok": True, "stat": current})
            except (OSError, ValueError) as exc:
                results.append({"path": item.get("path", ""), "ok": False, "error": str(exc)})
                if op == "delete":
                    break
        response = {"results": results}
        if op == "check" and req.get("capture_space") and all(row["ok"] for row in results):
            response["space"] = filesystem_space(req["files"])
        return response
    raise ValueError("未知操作")


if __name__ == "__main__":
    try:
        output = dispatch(json.load(sys.stdin))
    except Exception as exc:
        output = {"error": type(exc).__name__ + ": " + str(exc)}
    print(json.dumps(output, ensure_ascii=True))
