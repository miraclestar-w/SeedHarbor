"""Windows overrides for the SSH worker, executed after remote.py.

Deletion uses pinned Win32 handles, never a recursive path-based shell command.
The web host bundles this stdlib-only source; it is not imported on POSIX hosts.
"""
import ctypes
import ntpath
from contextlib import contextmanager, ExitStack
from ctypes import wintypes as wt
from seedharbor_paths import normalize as validate, within, is_root

kernel = ctypes.WinDLL('kernel32', use_last_error=True)


class FileInfo(ctypes.Structure):
    _fields_ = [('attrs', wt.DWORD), ('creation', wt.FILETIME), ('access', wt.FILETIME),
                ('write', wt.FILETIME), ('volume', wt.DWORD), ('size_hi', wt.DWORD),
                ('size_lo', wt.DWORD), ('links', wt.DWORD), ('ino_hi', wt.DWORD), ('ino_lo', wt.DWORD)]


class StandardInfo(ctypes.Structure):
    _fields_ = [('allocation', ctypes.c_longlong), ('size', ctypes.c_longlong),
                ('links', wt.DWORD), ('pending', ctypes.c_ubyte), ('directory', ctypes.c_ubyte)]


class BasicInfo(ctypes.Structure):
    _fields_ = [('creation', ctypes.c_longlong), ('access', ctypes.c_longlong),
                ('write', ctypes.c_longlong), ('change', ctypes.c_longlong), ('attrs', wt.DWORD)]


kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
kernel.CreateFileW.restype = wt.HANDLE
kernel.CloseHandle.argtypes = [wt.HANDLE]
kernel.GetFileInformationByHandle.argtypes = [wt.HANDLE, ctypes.POINTER(FileInfo)]
kernel.GetFileInformationByHandleEx.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
kernel.SetFileInformationByHandle.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
kernel.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
kernel.GetDiskFreeSpaceExW.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong)]
INVALID = ctypes.c_void_p(-1).value
REPARSE, DIRECTORY = 0x400, 0x10
WINDOWS_PROTECTED = {p.lower() for p in PROTECTED} | {'$recycle.bin', 'system volume information', 'windows', 'program files', 'program files (x86)', 'programdata'}


def winpath(path):
    path = validate(path).replace('/', '\\')
    return '\\\\?\\UNC\\' + path[2:] if path.startswith('\\\\') else '\\\\?\\' + path


def winerror():
    code = ctypes.get_last_error()
    if code in (2, 3):
        raise FileNotFoundError(code, '路径不存在')
    raise ctypes.WinError(code)


def info(handle, kind, structure):
    value = structure()
    if not kernel.GetFileInformationByHandleEx(handle, kind, ctypes.byref(value), ctypes.sizeof(value)):
        winerror()
    return value


def final_path(handle):
    buf = ctypes.create_unicode_buffer(32768)
    length = kernel.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
    if not length or length >= len(buf):
        winerror()
    path = buf.value
    if path.startswith('\\\\?\\UNC\\'):
        path = '\\\\' + path[8:]
    elif path.startswith('\\\\?\\'):
        path = path[4:]
    return validate(path)


def open_handle(path, *, delete=False, follow=False, observe_delete=False, read_directory=False):
    # Omit FILE_SHARE_DELETE: other processes cannot rename/relink pinned objects.
    flags = 0x02000000 | (0 if follow else 0x00200000)  # backup semantics / open reparse point
    share = (1 if delete or observe_delete else 3) | (4 if observe_delete else 0)
    # Attribute-only opens do not participate in Windows share-access checks.
    # Request FILE_READ_DATA / FILE_LIST_DIRECTORY to make our share restrictions
    # effective. No content is read: inspection still uses metadata calls only.
    access = 0x81 | (0x10000 if delete else 0)
    handle = kernel.CreateFileW(winpath(path), access, share, None, 3, flags, None)
    if handle == INVALID:
        winerror()
    try:
        basic = info(handle, 0, BasicInfo)
        if not follow and basic.attrs & REPARSE:
            raise ValueError('路径包含 Windows 目录联接、符号链接或云占位文件')
        if basic.attrs & DIRECTORY:
            sensitive = wt.DWORD()
            if kernel.GetFileInformationByHandleEx(handle, 23, ctypes.byref(sensitive), ctypes.sizeof(sensitive)):
                if sensitive.value & 1:
                    raise ValueError('此 Windows 目录启用了区分大小写，请通过 Linux 路径管理')
            elif ctypes.get_last_error() not in (1, 50, 87):
                winerror()
        return handle
    except Exception:
        kernel.CloseHandle(handle)
        raise


def ancestors(path):
    path = validate(path)
    drive, tail = ntpath.splitdrive(path)
    root = drive + '/'
    result, current = [root], root.rstrip('/')
    for part in tail.strip('/').split('/'):
        if part:
            current += '/' + part
            result.append(current)
    return result


@contextmanager
def held(path, *, delete=False, read_directory=False, observe_delete=False):
    handles = []
    try:
        parts = ancestors(path)
        for i, part in enumerate(parts):
            handle = open_handle(part, delete=delete and i == len(parts)-1,
                                 read_directory=read_directory and i == len(parts)-1,
                                 observe_delete=observe_delete and i == len(parts)-1)
            handles.append(handle)
            if i < len(parts)-1 and not info(handle, 0, BasicInfo).attrs & DIRECTORY:
                raise ValueError('父路径不是目录')
        yield handles[-1]
    finally:
        for handle in reversed(handles):
            kernel.CloseHandle(handle)


def win_record(path, handle):
    ident = FileInfo()
    if not kernel.GetFileInformationByHandle(handle, ctypes.byref(ident)):
        winerror()
    basic, standard = info(handle, 0, BasicInfo), info(handle, 1, StandardInfo)
    if not ident.volume or not (ident.ino_hi or ident.ino_lo):
        raise ValueError('文件系统未提供稳定文件身份，无法安全核对')
    directory = bool(basic.attrs & DIRECTORY)
    return {'path': validate(path), 'size': standard.size, 'allocated': standard.allocation,
            'dev': ident.volume, 'ino': ident.ino_hi << 32 | ident.ino_lo, 'nlink': standard.links,
            'mtime_ns': basic.write * 100, 'ctime_ns': basic.change * 100,
            'mode': (stat.S_IFDIR if directory else stat.S_IFREG) | (0o444 if basic.attrs & 1 else 0o666),
            'kind': 'directory' if directory else 'file'}


def protected(path, excludes):
    path = validate(path)
    return (bool(set(path.split('/')) & WINDOWS_PROTECTED)
            or any(p.lower().startswith(STAGING_PREFIX) for p in path.split('/'))
            or ntpath.basename(path).lower() in {p.lower() for p in SYSTEM_FILES}
            or path.endswith(('.parts', '.resume')) or any(within(path, p) for p in excludes))


def resolve_references(paths):
    rows = []
    for path in sorted(set(paths)):
        handle = None
        try:
            path = validate(path)
            # Retained references may use junctions; resolve their final target.
            handle = open_handle(path, follow=True)
            item = win_record(path, handle)
            if item['kind'] != 'file':
                raise ValueError('目标不是普通文件')
            rows.append({'path': path, 'status': 'file', 'target': final_path(handle),
                         'dev': item['dev'], 'ino': item['ino']})
        except FileNotFoundError:
            rows.append({'path': path, 'status': 'missing'})
        except (OSError, ValueError) as exc:
            rows.append({'path': path, 'status': 'error', 'reason': str(exc)})
        finally:
            if handle is not None:
                kernel.CloseHandle(handle)
    return rows


def check_retained_references(paths, files):
    requested = {(f['dev'], f['ino']) for f in files}
    requested_paths = {validate(f['path']) for f in files}
    for item in resolve_references(paths):
        if item['status'] == 'error':
            raise ValueError('无法核对保留任务文件：' + item['path'])
        if item.get('target') in requested_paths or (item.get('dev'), item.get('ino')) in requested:
            raise ValueError('文件仍被保留任务引用：' + item['path'])


def scan(roots, excludes, known=None, known_dirs=None):
    roots, excludes = [validate(r) for r in roots], [validate(r) for r in excludes]
    if not roots or any(is_root(r) for r in roots):
        raise ValueError('请选择具体下载目录，不能扫描整块盘或整个共享根目录')
    files, directories, errors, skipped, seen, seen_dirs = [], [], [], [], set(), set()
    reused = 0
    pending = list(roots)
    while pending:
        base = pending.pop()
        if base in seen_dirs:
            continue
        if protected(base, excludes):
            skipped.append(base)
            continue
        try:
            with held(base) as handle:
                item = win_record(base, handle)
                if item['kind'] != 'directory':
                    raise ValueError('扫描路径不是目录')
                seen_dirs.add(base)
                if known_dirs is None or known_dirs.get(base) != stat_signature(item):
                    directories.append(item)
                with os.scandir(winpath(base)) as entries:
                    for entry in entries:
                        path = validate(base.rstrip('/')+'/'+entry.name)
                        if protected(path, excludes):
                            skipped.append(path)
                            continue
                        try:
                            with held(path) as child:
                                row = win_record(path, child)
                                if row['kind'] == 'directory':
                                    pending.append(path)
                                    continue
                                if path in seen:
                                    continue
                                if len(seen) >= MAX_FILES:
                                    raise ValueError('文件数量达到扫描上限，请缩小范围')
                                seen.add(path)
                                if known is not None and known.get(path) == stat_signature(row):
                                    reused += 1
                                else:
                                    if path.endswith('.torrent'):
                                        row.update(torrent_hashes(winpath(path)))
                                    files.append(row)
                        except (OSError, ValueError) as exc:
                            errors.append({'path': path, 'reason': str(exc)})
                            if len(seen) >= MAX_FILES:
                                raise ValueError('文件数量达到扫描上限，请缩小范围')
        except (OSError, ValueError) as exc:
            errors.append({'path': base, 'reason': str(exc)})
            if len(seen) >= MAX_FILES:
                errors.extend({'path': p, 'reason': '扫描上限，尚未读取'} for p in pending)
                break
    value = {'files': files, 'directories': directories, 'roots': roots, 'excludes': excludes,
             'errors': errors, 'skipped': skipped, 'scanned_at': time.time(), 'directory_delta': known_dirs is not None,
             'sync_stats': {'reused': reused, 'updated': len(files), 'checked': len(seen)}}
    if known is not None:
        removed = [p for p in known if p not in seen and not any(within(p, e['path']) for e in errors)]
        value.update(delta=True, removed=removed)
        value['sync_stats']['removed'] = len(removed)
    if known_dirs is not None:
        value['removed_directories'] = [p for p in known_dirs if p not in seen_dirs and not any(within(p, e['path']) for e in errors)]
    return value


def inspect_files(paths, roots, hard_excludes):
    roots = [validate(r) for r in roots]
    if not roots or any(is_root(r) for r in roots):
        raise ValueError('请使用具体的下载目录')
    rows, directories = [], {}
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            bases = [r for r in roots if path != r and within(path, r)]
            if not bases or protected(path, hard_excludes):
                raise ValueError('路径不在允许范围内')
            with held(path) as handle:
                row = win_record(path, handle)
                if row['kind'] != 'file':
                    raise ValueError('路径不是普通文件')
                base = max(bases, key=len)
                for ancestor in ancestors(path)[:-1]:
                    if ancestor != base and within(ancestor, base) and ancestor not in directories:
                        with held(ancestor) as parent:
                            directories[ancestor] = win_record(ancestor, parent)
                rows.append({'path': path, 'status': 'file', 'file': row})
        except FileNotFoundError:
            rows.append({'path': path, 'status': 'missing'})
        except (OSError, ValueError) as exc:
            rows.append({'path': path, 'status': 'error', 'reason': str(exc)})
    return {'results': rows, 'directories': list(directories.values())}


def checked_file(item, roots, excludes, remove=False, approved_paths=(), hard_excludes=()):
    path = validate(item['path'])
    if (is_root(path) or not any(path != r and within(path, r) for r in roots)
            or protected(path, hard_excludes) or path not in approved_paths and protected(path, excludes)):
        raise ValueError('文件不在允许删除的扫描范围内')
    with ExitStack() as observers:
        observer = None
        next_link = item.get('_next_link') if remove else None
        with held(path, delete=remove) as handle:
            current = win_record(path, handle)
            if current['kind'] != 'file' or any(current[k] != item.get(k) for k in ('dev', 'ino', 'size', 'mtime_ns', 'ctime_ns', 'mode', 'nlink')):
                raise ValueError('文件自预览后发生变化或不是普通文件')
            if remove:
                if next_link:
                    # Observe a remaining approved name, not the name being
                    # removed. Holding the removed name delays NTFS ChangeTime
                    # until that last handle closes and produces a stale receipt.
                    observer = observers.enter_context(held(next_link, observe_delete=True))
                    other = win_record(next_link, observer)
                    if any(other[k] != current[k] for k in ('dev', 'ino', 'size', 'mtime_ns', 'ctime_ns', 'mode', 'nlink')):
                        raise ValueError('剩余硬链接自预览后发生变化，已停止')
                # All handles to the removed name close before reading the
                # remaining name. The observer continues to deny content writes.
                flags = wt.DWORD(3)
                if not kernel.SetFileInformationByHandle(handle, 21, ctypes.byref(flags), ctypes.sizeof(flags)):
                    winerror()
        if observer is not None:
            try:
                after = win_record(next_link, observer)
                current['after_unlink'] = {k: after[k] for k in ('nlink', 'ctime_ns')}
            except Exception as exc:
                # A write happened: propagate an unknown receipt, so the durable
                # journal reconciles paths instead of treating it as a failed unlink.
                raise RuntimeError('删除已发送，但剩余硬链接元数据未读到，需核对结果') from exc
        return current


def remove_empty_directory(item, roots, excludes, approved_paths=(), hard_excludes=()):
    path = validate(item['path'])
    if (is_root(path) or path in roots or not any(within(path, r) for r in roots)
            or protected(path, hard_excludes) or path not in approved_paths and protected(path, excludes)):
        raise ValueError('禁止移除根目录、排除目录或范围外目录')
    with held(path, delete=True) as handle:
        current = win_record(path, handle)
        if current['kind'] != 'directory' or any(current[k] != item.get(k) for k in ('dev', 'ino', 'mode')):
            raise ValueError('目录已变化，已保留')
        flags = wt.DWORD(3)
        if not kernel.SetFileInformationByHandle(handle, 21, ctypes.byref(flags), ctypes.sizeof(flags)):
            winerror()


def inspect_outcomes(paths):
    rows = []
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            with held(path) as handle:
                rows.append({'path': path, 'status': 'present', 'file': win_record(path, handle)})
        except FileNotFoundError:
            rows.append({'path': path, 'status': 'missing'})
        except (OSError, ValueError) as exc:
            rows.append({'path': path, 'status': 'error', 'reason': str(exc)})
    return {'results': rows}


def filesystem_space(items, *, resample=False):
    volumes, errors, seen = [], [], set()
    for item in items:
        key = (ntpath.splitdrive(validate(item['path']))[0], item['dev'])
        if key in seen:
            continue
        seen.add(key)
        path = item['path'] if resample else key[0]+'/'
        try:
            with held(path) as handle:
                identity = win_record(path, handle)
                if identity['dev'] != item['dev']:
                    raise ValueError('文件系统身份发生变化')
                fsid = str(identity['dev'])
                if resample and item.get('fsid') != fsid:
                    raise ValueError('文件系统身份发生变化')
                available, total, free = (ctypes.c_ulonglong() for _ in range(3))
                if not kernel.GetDiskFreeSpaceExW(winpath(path), ctypes.byref(available), ctypes.byref(total), ctypes.byref(free)):
                    winerror()
                volumes.append({'path': validate(path), 'dev': identity['dev'], 'fsid': fsid,
                                'available': available.value, 'total': total.value, 'free': free.value, 'checked_at': time.time()})
        except (OSError, ValueError) as exc:
            errors.append({'path': path, 'dev': item['dev'], 'reason': str(exc)})
    return {'volumes': volumes, 'errors': errors, 'checked_at': time.time()}


posix_dispatch = dispatch


def capacity(paths):
    rows, errors, directories = [], [], {}
    for path in sorted(set(paths)):
        try:
            path = validate(path)
            with held(path) as handle:
                item = win_record(path, handle)
                if item['kind'] != 'directory':
                    raise ValueError('路径不是普通目录')
                # Volume serial identifies the same volume via drive and UNC.
                directories.setdefault(item['dev'], []).append(path)
                if len(directories[item['dev']]) == 1:
                    rows.append(item)
        except (OSError, ValueError) as exc:
            errors.append({'path': path, 'reason': str(exc)})
    result = filesystem_space(rows)
    for volume in result['volumes']:
        volume['directories'] = directories[volume['dev']]
    result['errors'].extend(errors)
    return result


def dispatch(req):
    if req.get('op') == 'diagnose':
        results = []
        for path in req['paths'][:100]:
            try:
                path = validate(path)
            except ValueError:
                results.append({'path': path, 'status': 'invalid', 'writable_hint': False})
                continue
            try:
                with held(path, read_directory=True) as handle:
                    item = win_record(path, handle)
                status = 'ok' if item['kind'] == 'directory' else 'not_directory'
            except FileNotFoundError:
                status = 'missing'
            except PermissionError:
                status = 'permission'
            except ValueError:
                status = 'link'
            except OSError:
                status = 'error'
            results.append({'path': path, 'status': status, 'writable_hint': False})
        return {'results': results}
    if req.get('op') == 'probe':
        return {'python': sys.version.split()[0], 'hostname': os.environ.get('COMPUTERNAME', ''), 'platform': 'windows'}
    # Common orchestration calls the Windows overrides above. Guard all roots,
    # including drive/UNC roots which the POSIX root guard does not recognize.
    if req.get('op') in ('scan', 'inspect_files', 'check', 'delete', 'rmdir'):
        if any(is_root(r) for r in req.get('roots', [])):
            raise ValueError('禁止扫描或清理磁盘及共享根目录')
    if req.get('op') == 'delete':
        # Derive the observation path from this batch, never from client input.
        remaining, files, guards = {}, [], {}
        for item in reversed(req['files']):
            identity = (item.get('dev'), item.get('ino'))
            if identity in remaining and identity not in guards:
                guards[identity] = remaining[identity]
            files.append({**item, '_next_link': remaining.get(identity)})
            remaining[identity] = validate(item['path'])
        req = {**req, 'files': list(reversed(files))}
        # NTFS timestamps can share a clock tick. Keep a surviving name open
        # with writes denied across the entire batch, including the gap between
        # checked_file calls. Timestamp comparison alone cannot protect that gap.
        with ExitStack() as pinned:
            for identity, path in guards.items():
                handle = pinned.enter_context(held(path, observe_delete=True))
                current = win_record(path, handle)
                if (current['dev'], current['ino']) != identity:
                    raise ValueError('剩余硬链接已被替换，已停止')
            return posix_dispatch(req)
    return posix_dispatch(req)
