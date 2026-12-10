"""Explicit GitHub release checks. No tracker, path or connection data leaves the host."""
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import sys
import threading
import time
import tomllib
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import httpx

REPOSITORY = 'miraclestar-w/SeedHarbor'
RELEASES_URL = f'https://github.com/{REPOSITORY}/releases'
API_URL = f'https://api.github.com/repos/{REPOSITORY}/releases'
ATOM_URL = f'https://github.com/{REPOSITORY}/releases.atom'
ATOM_NS = '{http://www.w3.org/2005/Atom}'
MAX_ARCHIVE = 512 * 1024 * 1024
VERSION_PATTERN = r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:rc(0|[1-9]\d*))?'


def version_key(value):
    match = re.fullmatch(VERSION_PATTERN, value)
    if not match:
        raise ValueError('不支持的版本格式')
    major, minor, patch, rc = match.groups()
    return (int(major), int(minor), int(patch), 1 if rc is None else 0, int(rc or 0))


def current_version():
    source = Path(__file__).resolve().parent.parent / 'pyproject.toml'
    if not getattr(sys, 'frozen', False) and source.is_file():
        return tomllib.loads(source.read_text(encoding='utf-8'))['project']['version']
    return metadata.version('seedharbor')


def platform_key():
    system = {'darwin': 'macos', 'win32': 'windows'}.get(sys.platform, 'linux')
    arch = {'x86_64': 'x64', 'amd64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(platform.machine().lower(), '')
    return system, arch


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8') as stream:
        os.chmod(temp, 0o600)
        json.dump(value, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def select_release(rows, current, prereleases, system=None, arch=None):
    system, arch = (system, arch) if system else platform_key()
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or row.get('draft') or row.get('prerelease') and not prereleases:
            continue
        version = str(row.get('tag_name', '')).removeprefix('v')
        if row.get('tag_name') != 'v' + version:
            continue
        try:
            key = version_key(version)
        except ValueError:
            continue
        if key <= version_key(current) or 'rc' in version and not prereleases:
            continue
        name = f'SeedHarbor-{version}-{system}-{arch}.zip'
        assets = [a for a in row.get('assets', []) if a.get('name') == name and a.get('state') == 'uploaded']
        asset = assets[0] if len(assets) == 1 else {}
        digest = asset.get('digest') or ''
        url = asset.get('browser_download_url')
        expected_url = f'{RELEASES_URL}/download/v{version}/{name}'
        size = asset.get('size', 0)
        verified = (re.fullmatch(r'sha256:[0-9a-f]{64}', digest) is not None and
                    url == expected_url and type(size) is int and 0 < size <= MAX_ARCHIVE)
        candidates.append((key, {'version': version, 'name': name, 'url': expected_url,
            'release_url': f'{RELEASES_URL}/tag/v{version}', 'digest': digest if verified else '',
            'size': size if verified else 0, 'installable': verified,
            'notes': str(row.get('body') or '')[:12000], 'prerelease': bool(row.get('prerelease')),
            'id': row.get('id')}))
    return max(candidates, key=lambda row: row[0])[1] if candidates else None


def _fetch_verified_url(client, url, *, method='GET', limit=256 * 1024):
    current = url
    for _ in range(5):
        if not allowed_download_url(current, url):
            return None, 0
        with client.stream(method, current) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('location')
                if not location:
                    return None, 0
                current = str(response.url.join(location))
                continue
            if response.status_code != 200:
                return None, 0
            length = 0
            try:
                length = int(response.headers.get('content-length') or 0)
            except ValueError:
                length = 0
            if method == 'HEAD':
                return b'', length
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > limit:
                    return None, 0
            return bytes(body), length or len(body)
    return None, 0


def _parse_sha256sums(text):
    hashes = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and re.fullmatch(r'[0-9a-fA-F]{64}', parts[0]):
            hashes[parts[1].lstrip('*').strip()] = 'sha256:' + parts[0].lower()
    return hashes


def _parse_atom_versions(xml_bytes):
    root = ET.fromstring(xml_bytes)
    seen = {}
    for entry in root.findall(f'{ATOM_NS}entry'):
        tag = ''
        for link in entry.findall(f'{ATOM_NS}link'):
            href = link.attrib.get('href', '')
            if '/releases/tag/' in href:
                tag = href.rsplit('/releases/tag/', 1)[-1].strip()
                break
        if not tag:
            ident = (entry.findtext(f'{ATOM_NS}id') or '').strip()
            if '/' in ident:
                tag = ident.rsplit('/', 1)[-1].strip()
        version = tag.removeprefix('v')
        if tag != 'v' + version:
            continue
        try:
            key = version_key(version)
        except ValueError:
            continue
        seen[version] = key
    ordered = sorted(seen.items(), key=lambda item: item[1], reverse=True)
    picked = []
    for want_rc in (False, True):
        for version, _ in ordered:
            if ('rc' in version) == want_rc:
                picked.append(version)
                break
    return picked


def fetch_releases_via_atom(cache_path=None, system=None, arch=None):
    system, arch = (system, arch) if system else platform_key()
    cached = read_json(cache_path, {}) if cache_path else {}
    headers = {'Accept': 'application/atom+xml', 'User-Agent': 'SeedHarbor-update'}
    if (isinstance(cached, dict) and isinstance(cached.get('atom_etag'), str)
            and isinstance(cached.get('atom_rows'), list)
            and cached.get('atom_platform') == f'{system}-{arch}'):
        headers['If-None-Match'] = cached['atom_etag']
    with httpx.Client(timeout=httpx.Timeout(15, connect=5), follow_redirects=False,
                      headers={'User-Agent': 'SeedHarbor-update'}) as client:
        with client.stream('GET', ATOM_URL, headers=headers) as response:
            if response.status_code == 304 and isinstance(cached.get('atom_rows'), list):
                return cached['atom_rows']
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > 1024 * 1024:
                    raise RuntimeError('发布订阅信息过大，已停止检查。')
            etag = response.headers.get('etag')
        versions = _parse_atom_versions(bytes(body))
        rows = []
        for version in versions:
            tag = 'v' + version
            assets = []
            if system and arch:
                name = f'SeedHarbor-{version}-{system}-{arch}.zip'
                sums_url = f'{RELEASES_URL}/download/{tag}/SHA256SUMS'
                sums_bytes, _ = _fetch_verified_url(client, sums_url, limit=256 * 1024)
                digest = _parse_sha256sums(sums_bytes.decode('utf-8', 'replace')).get(name, '') if sums_bytes else ''
                asset_url = f'{RELEASES_URL}/download/{tag}/{name}'
                size = 0
                if digest:
                    _, size = _fetch_verified_url(client, asset_url, method='HEAD')
                if digest and 0 < size <= MAX_ARCHIVE:
                    assets.append({
                        'name': name,
                        'state': 'uploaded',
                        'digest': digest,
                        'browser_download_url': asset_url,
                        'size': size,
                    })
            notes_url = f'{RELEASES_URL}/download/{tag}/RELEASE-NOTES.md'
            notes_bytes, _ = _fetch_verified_url(client, notes_url, limit=64 * 1024)
            notes = notes_bytes.decode('utf-8', 'replace')[:12000] if notes_bytes else ''
            rows.append({
                'id': f'atom:{tag}',
                'tag_name': tag,
                'draft': False,
                'prerelease': 'rc' in version,
                'body': notes,
                'assets': assets,
            })
        if cache_path and etag:
            try:
                merged = dict(cached) if isinstance(cached, dict) else {}
                merged.update({'atom_etag': etag, 'atom_rows': rows, 'atom_platform': f'{system}-{arch}'})
                atomic_json(cache_path, merged)
            except OSError:
                pass
        return rows


def fetch_releases(cache_path=None):
    # Fixed HTTPS origin; no credentials, private query strings or arbitrary URL input.
    cached = read_json(cache_path, {}) if cache_path else {}
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'SeedHarbor-update'}
    if isinstance(cached, dict) and isinstance(cached.get('etag'), str) and isinstance(cached.get('rows'), list):
        headers['If-None-Match'] = cached['etag']
    with httpx.Client(timeout=httpx.Timeout(15, connect=5), follow_redirects=False) as client:
        with client.stream('GET', API_URL, params={'per_page': 100}, headers=headers) as response:
            if response.status_code == 304 and isinstance(cached.get('rows'), list):
                return cached['rows']
            if response.status_code == 403:
                try:
                    return fetch_releases_via_atom(cache_path=cache_path)
                except Exception:
                    if response.headers.get('x-ratelimit-remaining') == '0':
                        raise RuntimeError('当前网络访问 GitHub API 已达匿名速率上限（每小时 60 次），请稍后重试或直接打开发布页面。') from None
                    raise RuntimeError('暂时无法读取发布版本：仓库可能为私有、尚未开放访问，或 GitHub 请求受限。可稍后重试或打开发布页面。') from None
            if response.status_code in (401, 404):
                raise RuntimeError('暂时无法读取发布版本：仓库可能为私有、尚未开放访问，或 GitHub 请求受限。可稍后重试或打开发布页面。')
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > 4 * 1024 * 1024:
                    raise RuntimeError('版本信息过大，已停止检查。')
            rows = json.loads(body)
            if not isinstance(rows, list):
                raise RuntimeError('发布信息格式不正确。')
            etag = response.headers.get('etag')
            if cache_path and etag:
                try:
                    merged = dict(cached) if isinstance(cached, dict) else {}
                    merged.update({'etag': etag, 'rows': rows})
                    atomic_json(cache_path, merged)
                except OSError:
                    pass
            return rows


_DEFAULT_FETCH_RELEASES = fetch_releases


def _fetch_cached_releases(directory):
    if fetch_releases is _DEFAULT_FETCH_RELEASES:
        return fetch_releases(Path(directory) / 'updates/releases-cache.json')
    return fetch_releases()


def allowed_download_url(url, original):
    try:
        parsed = urlsplit(str(url))
        port = parsed.port
    except ValueError:
        return False
    return (parsed.scheme == 'https' and not parsed.username and not parsed.password and
            port in (None, 443) and not parsed.fragment and
            (str(url) == original or parsed.hostname == 'release-assets.githubusercontent.com'))


class UpdateManager:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.version = current_version()
        self.lock = threading.RLock()
        self.desktop = False
        self.install_callback = None
        self.testing = False
        self.release = None
        self.checking = False
        self.check_started = 0
        self.status = 'idle'
        self.message = '可手动检查新版本'
        self.checked_at = None
        self.settings = read_json(self.directory / 'update-settings.json', {})
        if not isinstance(self.settings, dict):
            self.settings = {}

    def public(self):
        with self.lock:
            return {'version': self.version, 'desktop': self.desktop,
                'can_install': bool(self.install_callback), 'status': self.status,
                'message': self.message, 'checked_at': self.checked_at,
                'auto_check': bool(self.settings.get('auto_check', True)) and self.desktop and not self.testing,
                'prereleases': bool(self.settings.get('prereleases', 'rc' in self.version)),
                'release_url': RELEASES_URL,
                'release': dict(self.release) if self.release else None,
                'last_result': read_json(self.directory / 'updates/result.json')}

    def preferences(self, automatic, prereleases):
        if type(automatic) is not bool or type(prereleases) is not bool:
            raise ValueError('请选择有效的更新选项。')
        with self.lock:
            if self.checking or self.status in ('downloading', 'installing'):
                raise ValueError('正在检查或安装更新，请稍后修改选项。')
            self.settings = {'auto_check': automatic, 'prereleases': prereleases}
            atomic_json(self.directory / 'update-settings.json', self.settings)
            self.release = None
            self.check_started = 0
            self.status = 'idle'
            self.message = '更新偏好已保存'
        return self.public()

    def check(self):
        with self.lock:
            if self.status in ('downloading', 'installing') or self.checking:
                return self.public()
            if time.monotonic() - self.check_started < 30:
                return self.public()
            self.check_started = time.monotonic()
            self.checking = True
            self.status, self.message = 'checking', '正在检查 GitHub 发布版本…'
        def work():
            try:
                release = select_release(_fetch_cached_releases(self.directory), self.version, self.public()['prereleases'])
                with self.lock:
                    self.release = release
                    self.status = 'available' if release else 'current'
                    self.message = ('发现新版本 ' + release['version']) if release else '当前更新通道没有更高版本'
                    self.checked_at = time.time()
            except Exception as exc:
                with self.lock:
                    self.release = None
                    self.status = 'error'
                    self.message = str(exc) if isinstance(exc, RuntimeError) else '无法连接 GitHub 检查更新，请检查网络后重试。'
            finally:
                with self.lock:
                    self.checking = False
        threading.Thread(target=work, name='seedharbor-check-update', daemon=True).start()
        return self.public()

    def install(self, version, progress):
        with self.lock:
            if (self.checking or self.status != 'available' or not self.install_callback or
                    not self.release or version != self.release['version'] or not self.release['installable']):
                raise ValueError('请先检查版本，选择有完整校验信息的对应桌面包。')
            selected = dict(self.release)
            self.status, self.message = 'downloading', '正在核对发布信息…'
        try:
            fresh = select_release(_fetch_cached_releases(self.directory), self.version, self.public()['prereleases'])
            if not fresh or any(fresh.get(k) != selected.get(k) for k in ('id', 'version', 'digest', 'size', 'url')):
                raise ValueError('发布版本在确认后发生变化，请重新检查并确认。')
            from .desktop_update import prepare
            nonce = prepare(self.directory, selected, progress)
            with self.lock:
                self.status, self.message = 'installing', '更新已校验，正在准备重启…'
            self.install_callback(nonce)
        except Exception as exc:
            with self.lock:
                self.status = 'error'
                self.message = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else '更新未完成，原版本仍可使用，请检查磁盘空间或稍后重试。'
            raise RuntimeError(self.message) from None
