"""On-demand read-only diagnostics and an allowlisted, path-free support export."""
import platform
import json
import socket
import time
from importlib.metadata import version, PackageNotFoundError

import httpx
import paramiko

from .ssh import HostKeyUnconfirmed, PythonUnavailable


ISSUES = {
    'authentication': ('认证未通过', '重新填写账号和密码；服务重启后需重新输入内存中的密码。'),
    'host_key': ('SSH 主机指纹已变化', '如确认主机已重装系统，请在 NAS 卡片中点击“重置指纹”后重连。'),
    'python': ('远程 Python 不可用', '在文件设备安装 Python 3.11+；Windows 可选择 python 或 py -3。'),
    'timeout': ('连接超时', '检查主机是否在线、端口、防火墙和局域网连通性。'),
    'network': ('无法建立连接', '检查地址、端口、DNS 和服务监听设置。'),
    'endpoint': ('管理接口地址不正确', '检查 WebUI / RPC 地址和反向代理前缀，确认返回的是下载器接口。'),
    'permission': ('账号权限不足', '检查文件设备的目录读取权限，以及下载器的管理权限。'),
    'unknown': ('检查未完成', '核对连接设置后重新诊断；可导出脱敏报告用于排查。'),
}
DIRECTORY = {
    'ok': ('目录可读取', '仅检查访问能力；删除权限与文件引用仍在清理前核对。'),
    'missing': ('未找到实际目录', '核对挂载状态及“下载器路径 → SSH 实际路径”映射。'),
    'permission': ('目录无法读取', '给 SSH 账号授予目录读取、遍历权限，再重新诊断。'),
    'link': ('路径包含符号链接或不安全别名', '在扫描范围或路径映射中填写设备上的实际目录。'),
    'not_directory': ('路径不是目录', '扫描范围应填写目录；检查下载器保存路径和路径映射。'),
    'invalid': ('路径格式不适用于此设备', 'Windows 使用盘符或 UNC；Linux / macOS 使用绝对路径。'),
    'error': ('目录检查未完成', '检查路径、挂载和账号权限后重新诊断。'),
}


def classify_error(exc):
    if isinstance(exc, (paramiko.AuthenticationException, paramiko.PasswordRequiredException)):
        code = 'authentication'
    elif isinstance(exc, (HostKeyUnconfirmed, paramiko.BadHostKeyException)):
        code = 'host_key'
    elif isinstance(exc, PythonUnavailable):
        code = 'python'
    elif isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        code = 'timeout'
    elif isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        code = 'authentication' if status in (401, 403) else 'endpoint' if status in (404, 405) else 'unknown'
    elif isinstance(exc, (httpx.ConnectError, socket.gaierror, ConnectionError, paramiko.ssh_exception.NoValidConnectionsError)):
        code = 'network'
    elif isinstance(exc, PermissionError):
        code = 'permission'
    elif isinstance(exc, RuntimeError) and str(exc).startswith(('qBittorrent 登录失败', 'qBittorrent 需要登录')):
        code = 'authentication'
    elif isinstance(exc, json.JSONDecodeError) or isinstance(exc, ValueError) and str(exc) == 'invalid version':
        code = 'endpoint'
    else:
        code = 'unknown'
    title, action = ISSUES[code]
    return {'code': code, 'detail': title, 'action': action}


def collect(connection, roots, status, qb_factory, tr_factory, nas_factory, progress):
    started = time.time()
    progress(0, 2, '检查下载器认证与 SSH 环境…')
    health = status.check(connection, qb_factory, nas_factory, force=True, transmission_factory=tr_factory)
    deadline = time.monotonic() + 35
    while health.get('checking') and time.monotonic() < deadline:
        time.sleep(0.1)
        health = status.view()
    if health.get('checking'):
        raise RuntimeError('连接检查仍未结束，请稍后重新诊断。')
    checks = []
    for service in ('qb', 'transmission', 'nas'):
        value = health[service]
        checks.append({'service': service, **{k: value.get(k) for k in ('status', 'checked_at', 'latency_ms', 'detail', 'code', 'action')}})
    progress(1, 2, '检查扫描目录与路径映射，不遍历文件…')
    directories = []
    if health['nas']['status'] == 'online' and roots:
        try:
            with nas_factory(connection) as nas:
                rows = nas.run({'op': 'diagnose', 'paths': roots[:100]}, timeout=30)['results']
            by_path = {r.get('path'): r for r in rows}
            for path in roots[:100]:
                code = by_path.get(path, {}).get('status', 'error')
                if code not in DIRECTORY:
                    code = 'error'
                title, action = DIRECTORY[code]
                directories.append({'path': path, 'code': code, 'detail': title, 'action': action,
                                    'writable_hint': by_path.get(path, {}).get('writable_hint') is True})
        except Exception as exc:
            issue = classify_error(exc)
            checks.append({'service': 'directories', 'status': 'offline', 'checked_at': time.time(), **issue})
    progress(2, 2, '只读诊断完成')
    return {'started': started, 'finished': time.time(), 'checks': checks, 'directories': directories,
            'directory_count': len(roots), 'omitted_directories': max(0, len(roots)-100),
            'no_roots': not roots}


def support_export(report, snapshot, policy):
    # Never export arbitrary exception messages, connection objects or raw paths.
    dependencies = {}
    for name in ('seedharbor', 'fastapi', 'httpx', 'paramiko'):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            dependencies[name] = 'not-installed'
    checks = [{k: row.get(k) for k in ('service', 'status', 'checked_at', 'latency_ms', 'code')}
              for row in (report or {}).get('checks', [])]
    directories = [{'index': i+1, 'code': row['code'], 'writable_hint': row['writable_hint']}
                   for i, row in enumerate((report or {}).get('directories', []))]
    snap = snapshot or {}
    return {'format': 'seedharbor-diagnostics', 'version': 1, 'created_at': time.time(),
            'environment': {'system': platform.system(), 'python': platform.python_version(), 'dependencies': dependencies},
            'checks': checks, 'directories': directories,
            'counts': {'tasks': len(snap.get('torrents', [])), 'files': len((snap.get('disk') or {}).get('files', [])),
                       'path_maps': len(policy.path_maps), 'exclude_paths': len(policy.exclude_paths)},
            'state': {'files_complete': bool(snap.get('files_complete')), 'disk_scanned': bool(snap.get('disk')),
                      'needs_refresh': bool(snap.get('needs_refresh'))}}
