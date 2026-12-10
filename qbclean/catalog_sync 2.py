"""Sync site mappings, release groups, site profiles, and missing icons from GitHub."""
import json
import os
import re
import time
import uuid
from pathlib import Path

import httpx

from . import qb_labels, releases, site_profiles, sites

REPOSITORY = 'miraclestar-w/SeedHarbor'
BRANCH = 'main'
RAW_BASE = f'https://raw.githubusercontent.com/{REPOSITORY}/{BRANCH}/'
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_ICON_BYTES = 512 * 1024
MAX_NEW_ICONS = 100
ICON_NAME = re.compile(r'^[A-Za-z0-9._-]+\.(?:png|ico|svg|webp|jpg|jpeg)$')
BUILTIN_ICONS = Path(__file__).parent / 'static/site-icons'

FILES = (
    ('site-mappings.json', 'qbclean/data/site-mappings.json'),
    ('pt-depiler.json', 'qbclean/data/pt-depiler.json'),
    ('site-profiles.json', 'qbclean/data/site-profiles.json'),
    ('release-groups.json', 'qbclean/data/release-groups.json'),
)


def _atomic_write_bytes(path, payload):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.parent / f'{path.name}.{uuid.uuid4().hex[:8]}.tmp'
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _validate_json(name, data):
    if not isinstance(data, dict):
        raise ValueError(f'{name} 格式不正确')
    if name == 'site-mappings.json':
        if not isinstance(data.get('hosts', {}), dict) or not isinstance(data.get('sites', []), list):
            raise ValueError('site-mappings.json 缺少有效的 hosts 或 sites 字段')
    elif name == 'pt-depiler.json':
        if not isinstance(data.get('sites'), list):
            raise ValueError('pt-depiler.json 缺少有效的 sites 列表')
    elif name == 'site-profiles.json':
        site_profiles.validate_profiles(data)
    elif name == 'release-groups.json':
        if not isinstance(data.get('sites'), list) or not isinstance(data.get('sources'), dict):
            raise ValueError('release-groups.json 缺少有效的 sites 或 sources 字段')
    return data


def _icon_filename(icon_value):
    if not isinstance(icon_value, str) or not icon_value:
        return ''
    name = icon_value.rsplit('/', 1)[-1]
    return name if ICON_NAME.fullmatch(name) else ''


def _fetch_bytes(client, relative_path, limit):
    url = RAW_BASE + relative_path
    with client.stream('GET', url, headers={'User-Agent': 'SeedHarbor-catalog-sync'}) as response:
        if response.status_code == 404:
            return None
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > limit:
                raise ValueError(f'{relative_path} 超过允许大小上限')
        return bytes(body)


def apply_cached(data_dir):
    root = Path(data_dir) / 'catalog'
    icon_dir = root / 'site-icons'
    pt_depiler = _read_json(root / 'pt-depiler.json')
    site_mappings = _read_json(root / 'site-mappings.json')
    profiles = _read_json(root / 'site-profiles.json')
    rel_groups = _read_json(root / 'release-groups.json')
    if pt_depiler is not None or site_mappings is not None or icon_dir.is_dir():
        sites.reload_catalog(
            pt_depiler=pt_depiler if isinstance(pt_depiler, dict) and isinstance(pt_depiler.get('sites'), list) else None,
            site_mappings=site_mappings if isinstance(site_mappings, dict) else None,
            icon_dir=icon_dir if icon_dir.is_dir() else None,
        )
        qb_labels.reload_names()
    if isinstance(profiles, dict) and isinstance(profiles.get('groups'), list) and isinstance(profiles.get('sites'), dict):
        try:
            site_profiles.reload_profiles(profiles)
        except ValueError:
            # Keep the bundled/current catalog when an old cache is invalid.
            pass
    if isinstance(rel_groups, dict) and isinstance(rel_groups.get('sites'), list) and isinstance(rel_groups.get('sources'), dict):
        releases.reload_releases(rel_groups)


def catalog_status(data_dir):
    meta = _read_json(Path(data_dir) / 'catalog/meta.json') or {}
    return {
        'repository': REPOSITORY,
        'branch': BRANCH,
        'synced_at': meta.get('synced_at'),
        'counts': {
            'sites': len(sites.BY_ID),
            'mapped_hosts': len(sites.SITE_MAPPINGS.get('hosts', {})),
            'profiles': len(site_profiles.CATALOG.get('sites', {})),
            'release_groups': len(releases.GROUPS),
            'cached_icons': meta.get('cached_icons', 0),
        },
    }


def sync_from_github(data_dir, *, client=None):
    root = Path(data_dir) / 'catalog'
    icon_dir = root / 'site-icons'
    own_client = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(20, connect=8), follow_redirects=False)
    downloaded = {}
    try:
        for name, remote_path in FILES:
            raw = _fetch_bytes(http, remote_path, MAX_JSON_BYTES)
            if raw is None:
                continue
            try:
                parsed = json.loads(raw.decode('utf-8'))
            except (ValueError, UnicodeError) as exc:
                raise ValueError(f'{name} 不是有效的 JSON 文件') from exc
            downloaded[name] = (_validate_json(name, parsed), raw)
        if not downloaded:
            raise RuntimeError('未能从 GitHub 读取到任何资料文件，请检查仓库访问状态')

        # Fetch missing icons referenced by newly synced catalogs.
        wanted_icons = set()
        for key in ('pt-depiler.json', 'site-mappings.json'):
            if key in downloaded:
                for site in downloaded[key][0].get('sites', []):
                    icon = _icon_filename(site.get('icon', ''))
                    if icon and not (BUILTIN_ICONS / icon).is_file() and not (icon_dir / icon).is_file():
                        wanted_icons.add(icon)

        new_icons = 0
        for icon in sorted(wanted_icons)[:MAX_NEW_ICONS]:
            payload = _fetch_bytes(http, f'qbclean/static/site-icons/{icon}', MAX_ICON_BYTES)
            if payload:
                _atomic_write_bytes(icon_dir / icon, payload)
                new_icons += 1
    except httpx.HTTPError as exc:
        raise RuntimeError(f'从 GitHub 同步资料失败：{type(exc).__name__}，请检查网络后重试') from None
    finally:
        if own_client:
            http.close()

    for name, (_, raw) in downloaded.items():
        _atomic_write_bytes(root / name, raw)

    cached_icons = len(list(icon_dir.glob('*'))) if icon_dir.is_dir() else 0
    meta = {
        'synced_at': time.time(),
        'repository': REPOSITORY,
        'branch': BRANCH,
        'updated_files': sorted(downloaded.keys()),
        'new_icons': new_icons,
        'cached_icons': cached_icons,
    }
    _atomic_write_bytes(root / 'meta.json', json.dumps(meta, ensure_ascii=False).encode('utf-8'))
    apply_cached(data_dir)
    return {**catalog_status(data_dir), 'updated_files': meta['updated_files'], 'new_icons': new_icons}
