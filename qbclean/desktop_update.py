"""Side-by-side desktop upgrades: verify first, switch only after healthy startup.

The original application stays usable. All stages, previous versions and rollback
records live in the user's private application data directory; no NAS is touched.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile

import httpx

from .runtime import DataLock
from .updates import (MAX_ARCHIVE, allowed_download_url, atomic_json, current_version,
                      platform_key, read_json, version_key)

APP_ID = 'app.seedharbor.desktop'
NONCE = re.compile(r'[0-9a-f]{32}')


def bundle_name(system=None):
    return 'SeedHarbor.app' if (system or platform_key()[0]) == 'macos' else 'SeedHarbor'


def binary(root, system=None):
    return Path(root) / ('Contents/MacOS/SeedHarbor' if (system or platform_key()[0]) == 'macos' else 'SeedHarbor.exe')


def build_info(root, system=None):
    folder = 'Contents/Resources' if (system or platform_key()[0]) == 'macos' else '_internal'
    return Path(root) / folder / 'seedharbor-build.json'


def running_bundle():
    if not getattr(sys, 'frozen', False):
        raise ValueError('源码运行不支持桌面自动安装。')
    executable = Path(sys.executable).resolve()
    return executable.parents[2] if sys.platform == 'darwin' else executable.parent


def validate_bundle(root, version, system=None, arch=None):
    system, arch = (system, arch) if system else platform_key()
    root = Path(root)
    expected = {'app_id': APP_ID, 'version': version, 'platform': system, 'arch': arch}
    info = read_json(build_info(root, system), {})
    if not isinstance(info, dict) or any(info.get(k) != v for k, v in expected.items()):
        raise ValueError('更新包的应用、版本或系统架构不匹配。')
    if root.is_symlink() or not binary(root, system).is_file():
        raise ValueError('更新包缺少正确的启动文件。')
    resolved = root.resolve()
    for path in root.rglob('*'):
        if path.is_symlink():
            try:
                target = path.resolve(strict=True)
            except (OSError, RuntimeError):
                raise ValueError('更新包含无效链接。') from None
            if not target.is_relative_to(resolved):
                raise ValueError('更新包链接指向应用目录之外。')
        elif not path.is_file() and not path.is_dir():
            raise ValueError('更新包含不支持的特殊文件。')
    return binary(root, system)


def child_environment():
    env = {k: v for k, v in os.environ.items() if not k.startswith(('QBCLEAN_', 'PYTHON', 'UV_')) and k != 'VIRTUAL_ENV'}
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    env['PYTHONUTF8'] = '1'
    return env


def spawn(command):
    kwargs = {'env': child_environment(), 'stdin': subprocess.DEVNULL,
              'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
    if os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    else:
        kwargs['start_new_session'] = True
    return subprocess.Popen([str(value) for value in command], **kwargs)


def stage_path(data, nonce):
    if not isinstance(nonce, str) or not NONCE.fullmatch(nonce):
        raise ValueError('更新记录无效。')
    base = Path(data).resolve() / 'updates'
    path = base / 'versions' / nonce
    if any(p.is_symlink() for p in (base, base / 'versions', path)):
        raise ValueError('更新目录不能是符号链接。')
    return path


def payload_path(data, pointer):
    stage = stage_path(data, pointer['nonce'])
    if (stage / 'payload').is_symlink():
        raise ValueError('更新内容目录不能是符号链接。')
    return stage / 'payload' / bundle_name()


def pending(data, nonce=None):
    value = read_json(Path(data) / 'updates/pending.json')
    if not isinstance(value, dict) or not NONCE.fullmatch(str(value.get('nonce', ''))):
        raise ValueError('找不到有效的待安装更新。')
    if nonce is not None and value['nonce'] != nonce:
        raise ValueError('更新确认已失效。')
    stage_path(data, value['nonce'])
    return value


def extract_archive(archive, destination, system=None):
    """Do not extract through links, special files, case aliases or unsafe names."""
    system = system or platform_key()[0]
    root_name = bundle_name(system)
    destination = Path(destination)
    destination.mkdir(mode=0o700)
    links, seen = [], set()
    with zipfile.ZipFile(archive) as z:
        rows = z.infolist()
        total = sum(row.file_size for row in rows)
        if len(rows) > 20000 or total > 2 * 1024**3 or total > shutil.disk_usage(destination).free - 32 * 1024**2:
            raise ValueError('更新包展开后过大，或本机磁盘空间不足。')
        for row in rows:
            # ZipInfo normalizes backslashes on Windows and truncates NULs.
            # Validate its original archive name before using the parsed name.
            raw = row.orig_filename.rstrip('/')
            parts = PurePosixPath(raw).parts
            if (not parts or raw.startswith('/') or '\\' in raw or any(p in ('', '.', '..') for p in raw.split('/')) or
                    any(p.rstrip(' .') != p or re.search(r'[<>:"|?*\x00-\x1f]', p) for p in parts)):
                raise ValueError('更新包包含不安全路径。')
            if parts[0] == '__MACOSX':
                continue
            if parts[0] != root_name:
                raise ValueError('更新包的顶层目录不正确。')
            if system == 'windows' and any(re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', p) for p in parts):
                raise ValueError('更新包含 Windows 保留路径。')
            key = raw.casefold()
            if key in seen:
                raise ValueError('更新包包含重复路径。')
            seen.add(key)
            path = destination.joinpath(*parts)
            mode = row.external_attr >> 16
            kind = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode):
                if system == 'windows' or row.file_size > 4096:
                    raise ValueError('更新包包含不支持的链接。')
                links.append((path, z.read(row).decode('utf-8')))
                continue
            if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValueError('更新包包含特殊文件。')
            if row.is_dir():
                path.mkdir(mode=0o755, parents=True, exist_ok=True)
            else:
                path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                with z.open(row) as source, path.open('xb') as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                path.chmod(0o755 if mode & 0o111 else 0o644)
        # Links are created only after all regular files, never followed while writing.
        for path, target in links:
            if path.exists() or path.is_symlink() or Path(target).is_absolute() or '\x00' in target:
                raise ValueError('更新包链接无效。')
            path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            if not (path.parent / target).resolve().is_relative_to((destination / root_name).resolve()):
                raise ValueError('更新包链接超出应用目录。')
            path.symlink_to(target)
    return destination / root_name


def download(release, path, progress):
    original, url = release['url'], release['url']
    deadline = time.monotonic() + 600
    with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=False) as client:
        for redirect in range(5):
            if not allowed_download_url(url, original):
                raise ValueError('更新下载跳转到非官方地址，已停止。')
            with client.stream('GET', url, headers={'Accept-Encoding': 'identity', 'User-Agent': 'SeedHarbor-update'}) as response:
                if response.is_redirect:
                    url = str(response.url.join(response.headers.get('location', '')))
                    continue
                response.raise_for_status()
                count, digest = 0, hashlib.sha256()
                with Path(path).open('xb') as output:
                    for chunk in response.iter_bytes(1024 * 256):
                        count += len(chunk)
                        if count > min(release['size'], MAX_ARCHIVE) or time.monotonic() > deadline:
                            raise ValueError('更新包超出预计大小或下载超时。')
                        output.write(chunk)
                        digest.update(chunk)
                        progress(count, release['size'], '正在下载更新…')
                if count != release['size'] or 'sha256:' + digest.hexdigest() != release['digest']:
                    raise ValueError('更新包校验失败，已停止安装。')
                return
    raise ValueError('更新下载重定向过多。')


def health_check(executable, report, version):
    process = spawn([executable, '--backend-test', report])
    try:
        code = process.wait(timeout=150)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)
        raise ValueError('新版本启动验证超时，继续保留原版本。') from None
    result = read_json(report, {})
    if code != 0 or result.get('status') != 'passed' or result.get('app_version') != version:
        raise ValueError('新版本启动验证未通过，继续保留原版本。')


def prepare(data, release, progress):
    data = Path(data)
    if (data / 'updates/pending.json').exists():
        raise ValueError('已有更新等待完成，请重新打开应用恢复。')
    validate_bundle(running_bundle(), current_version())
    if version_key(release['version']) <= version_key(current_version()):
        raise ValueError('只能安装比当前版本更新的发布包。')
    nonce = uuid.uuid4().hex
    stage = stage_path(data, nonce)
    stage.mkdir(mode=0o700, parents=True)
    atomic_json(stage / 'stage.json', {'app_id': APP_ID, 'nonce': nonce, 'version': release['version']})
    try:
        if shutil.disk_usage(stage).free < release['size'] * 3 + 128 * 1024**2:
            raise ValueError('本机磁盘空间不足，无法暂存更新和回退版本。')
        archive = stage / 'download.zip'
        download(release, archive, progress)
        progress(0, 0, '正在校验并展开更新包…')
        root = extract_archive(archive, stage / 'payload')
        executable = validate_bundle(root, release['version'])
        progress(0, 0, '正在验证新版本能否启动…')
        health_check(executable, stage / 'health.json', release['version'])
        archive.unlink()
        pointer = {'nonce': nonce, 'version': release['version'], 'digest': release['digest']}
        atomic_json(stage / 'installed.json', pointer)
        plan = {**pointer, 'parent_pid': os.getpid(), 'previous': read_json(data / 'updates/current.json'),
                'fallback': str(Path(sys.executable).resolve()), 'created_at': time.time()}
        atomic_json(data / 'updates/pending.json', plan)
        return nonce
    except BaseException:
        # Only this freshly created, private staging directory can be removed.
        shutil.rmtree(stage)
        raise


def process_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_uint32()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def backup_data(data, stage):
    backup = stage / 'data-backup'
    backup.mkdir(mode=0o700)
    names = []
    for path in Path(data).glob('*.json'):
        if path.is_symlink() or not path.is_file():
            raise ValueError('应用数据包含不支持的链接，已停止更新。')
        shutil.copy2(path, backup / path.name)
        (backup / path.name).chmod(0o600)
        names.append(path.name)
    atomic_json(stage / 'backup.json', {'files': names})


def restore_data(data, stage):
    manifest = read_json(stage / 'backup.json')
    if manifest is None:
        return
    names = manifest['files']
    if not all(isinstance(n, str) and Path(n).name == n and n.endswith('.json') for n in names):
        raise ValueError('回退备份记录无效。')
    for name in names:
        source = stage / 'data-backup' / name
        if source.is_symlink() or not source.is_file():
            raise ValueError('回退备份不完整。')
    for name in names:
        source, target = stage / 'data-backup' / name, Path(data) / name
        temp = target.with_suffix('.restore.tmp')
        shutil.copy2(source, temp)
        temp.replace(target)
    for path in Path(data).glob('*.json'):
        if path.name not in names:
            path.unlink()


def rollback(data, plan, message):
    stage = stage_path(data, plan['nonce'])
    with DataLock(data):
        restore_data(data, stage)
        pointer = Path(data) / 'updates/current.json'
        if plan.get('previous'):
            atomic_json(pointer, plan['previous'])
        else:
            pointer.unlink(missing_ok=True)
        atomic_json(Path(data) / 'updates/result.json', {'status': 'rolled_back', 'version': plan['version'],
            'message': message, 'finished_at': time.time()})
        (Path(data) / 'updates/pending.json').unlink(missing_ok=True)


def recover_interrupted(data):
    path = Path(data) / 'updates/pending.json'
    if not path.exists():
        return
    plan = pending(data)
    if read_json(stage_path(data, plan['nonce']) / 'committed.json', {}).get('nonce') == plan['nonce']:
        path.unlink()
        return
    if any(process_alive(plan.get(key)) for key in ('parent_pid', 'installer_pid', 'child_pid')):
        raise RuntimeError('泊种正在安装更新，请稍候再打开。')
    rollback(data, plan, '上次更新被中断，已恢复更新前的数据和版本。')


def redirect_installed(data):
    recover_interrupted(data)
    pointer = read_json(Path(data) / 'updates/current.json')
    if not pointer:
        return False
    try:
        if version_key(pointer['version']) <= version_key(current_version()):
            return False
        root = payload_path(data, pointer)
        if read_json(root.parent.parent / 'installed.json') != pointer:
            raise ValueError('更新记录不匹配')
        executable = validate_bundle(root, pointer['version'])
        spawn([executable, '--update-data', Path(data).resolve()])
        return True
    except (OSError, ValueError, KeyError):
        atomic_json(Path(data) / 'updates/result.json', {'status': 'rolled_back',
            'message': '已安装的更新不完整，已使用原程序启动。', 'finished_at': time.time()})
        return False


def run_installer(data, nonce, *, launch_fallback=True):
    """Runs in the old binary after its window closes; never replaces that binary."""
    data = Path(data).resolve()
    plan = pending(data, nonce)
    if Path(plan['fallback']).resolve() != Path(sys.executable).resolve():
        raise ValueError('更新必须由原程序完成。')
    plan['installer_pid'] = os.getpid()
    atomic_json(data / 'updates/pending.json', plan)
    stage = stage_path(data, nonce)
    child = None
    try:
        deadline = time.monotonic() + 90
        while process_alive(plan['parent_pid']):
            if time.monotonic() > deadline:
                raise RuntimeError('原程序尚未退出，更新已取消。')
            time.sleep(.1)
        with DataLock(data):
            validate_bundle(payload_path(data, plan), plan['version'])
            backup_data(data, stage)
        child = spawn([binary(payload_path(data, plan)), '--update-trial', nonce, '--update-data', data])
        plan['child_pid'] = child.pid
        atomic_json(data / 'updates/pending.json', plan)
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            ready = read_json(stage / 'ready.json', {})
            if ready.get('nonce') == nonce and ready.get('version') == plan['version']:
                pointer = {key: plan[key] for key in ('nonce', 'version', 'digest')}
                atomic_json(data / 'updates/current.json', pointer)
                atomic_json(data / 'updates/result.json', {'status': 'installed', 'version': plan['version'],
                    'message': '已完成更新，配置和历史已保留。', 'finished_at': time.time()})
                atomic_json(stage / 'committed.json', {'nonce': nonce})
                (data / 'updates/pending.json').unlink()
                if plan.get('test_exit_on_commit'):
                    if child.wait(timeout=60) != 0:
                        raise RuntimeError('更新验收进程未正常退出。')
                return 0
            if child.poll() is not None:
                raise RuntimeError('新版本无法正常启动，已回退到原版本。')
            time.sleep(.1)
        raise RuntimeError('新版本启动超时，已回退到原版本。')
    except Exception as exc:
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=15)
        message = str(exc) if isinstance(exc, RuntimeError) else '更新未完成，已回退到原版本。'
        rollback(data, plan, message)
        if launch_fallback:
            spawn([sys.executable, '--update-data', data])
        return 1


def trial_ready(data, nonce, backend):
    plan = pending(data, nonce)
    executable = binary(payload_path(data, plan)).resolve()
    if executable != Path(sys.executable).resolve() or plan['version'] != current_version():
        raise ValueError('试运行程序与更新记录不一致。')
    stage = stage_path(data, nonce)
    atomic_json(stage / 'ready.json', {'nonce': nonce, 'version': current_version()})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if read_json(stage / 'committed.json', {}).get('nonce') == nonce:
            with backend.module.state.lock:
                backend.module.state.shutting_down = False
            return
        if not process_alive(plan.get('installer_pid')):
            break
        time.sleep(.1)
    raise RuntimeError('更新确认未完成，请退出后重新打开原程序恢复。')


def check_packaged_update(directory):
    """Exercise a real frozen child and native window using only temporary data."""
    data = Path(directory) / 'isolated-data'
    data.mkdir()
    atomic_json(data / 'user-marker.json', {'preserved': True})
    nonce = uuid.uuid4().hex
    stage = stage_path(data, nonce)
    root = stage / 'payload' / bundle_name()
    root.parent.mkdir(parents=True)
    shutil.copytree(running_bundle(), root, symlinks=True)
    validate_bundle(root, current_version())
    health_check(binary(root), stage / 'health.json', current_version())
    plan = {'nonce': nonce, 'version': current_version(), 'digest': 'sha256:' + '0' * 64,
            'parent_pid': 0, 'previous': None, 'fallback': str(Path(sys.executable).resolve()),
            'test_exit_on_commit': True}
    atomic_json(stage / 'installed.json', {k: plan[k] for k in ('nonce', 'version', 'digest')})
    atomic_json(data / 'updates/pending.json', plan)
    if run_installer(data, nonce, launch_fallback=False) != 0:
        raise RuntimeError('打包后的自动更新流程未通过。')
    if read_json(data / 'user-marker.json') != {'preserved': True}:
        raise RuntimeError('更新改变了原有数据。')
    return {'status': 'passed', 'platform': sys.platform, 'app_version': current_version(),
            'side_by_side_install': 'passed', 'native_relaunch': 'passed',
            'data_preserved': 'passed', 'real_user_data': 'not_accessed'}
