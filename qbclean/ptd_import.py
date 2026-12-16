"""Import site directory entries, encrypted credentials, and snapshots from PT-Depiler (PTD) backups."""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import time
from typing import Any
from urllib.parse import urlsplit
import uuid
import zipfile

from .site_adapters import infer_adapter_mode, parse_number, parse_size_bytes
from .sites import BY_ID, public_site_url, site_homepage

MAX_BACKUP_BYTES = 20 * 1024 * 1024
MAX_MEMBER_BYTES = 16 * 1024 * 1024

_API_KEY_FIELDS = (
    'apikey', 'api_key', 'x-api-key', 'x_api_key', 'token', 'accesstoken',
    'access_token', 'key', 'authorization', 'authkey', 'pgk',
)


def _norm_host(raw: str) -> str:
    text = str(raw or '').strip()
    if not text:
        return ''
    if '://' not in text:
        text = 'https://' + text.lstrip('./')
    host = (urlsplit(text).hostname or '').lower().rstrip('.')
    return host[4:] if host.startswith('www.') else host


def _build_host_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for sid, meta in BY_ID.items():
        for h in meta.get('hosts') or ():
            nh = _norm_host(h)
            if nh:
                index.setdefault(nh, sid)
        hp = site_homepage(sid)
        if hp:
            nh = _norm_host(hp)
            if nh:
                index.setdefault(nh, sid)
    return index


def _match_site_id(slug: str, homepage: str, host_index: dict[str, str]) -> str:
    clean = str(slug or '').strip().lower()
    if clean:
        if clean in BY_ID:
            return clean
        if f'ptd:{clean}' in BY_ID:
            return f'ptd:{clean}'
        if clean.startswith('ptd:') and clean in BY_ID:
            return clean
    host = _norm_host(homepage)
    if host:
        if host in host_index:
            return host_index[host]
        parts = host.split('.')
        if len(parts) >= 2:
            root = '.'.join(parts[-2:])
            for h, sid in host_index.items():
                if h == root or h.endswith('.' + root):
                    return sid
    return ''


def _extract_api_key(site_cfg: dict[str, Any]) -> str:
    candidates: list[dict[str, Any]] = [site_cfg]
    for sub in ('inputSetting', 'auth', 'settings', 'config', 'headers'):
        val = site_cfg.get(sub)
        if isinstance(val, dict):
            candidates.append(val)
    for mapping in candidates:
        lower_map = {str(k).lower(): v for k, v in mapping.items()}
        for key in _API_KEY_FIELDS:
            val = lower_map.get(key)
            if isinstance(val, str) and val.strip():
                token = val.strip()
                if token.lower().startswith('bearer '):
                    token = token[7:].strip()
                return token
    return ''


def _cookie_items_to_header(items: Any) -> str:
    if isinstance(items, str):
        return items.strip()
    if not isinstance(items, list):
        return ''
    now = time.time()
    pairs: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip()
        value = str(item.get('value') or '').strip()
        if not name or not value:
            continue
        exp = item.get('expirationDate')
        if isinstance(exp, (int, float)) and exp > 0 and exp < now:
            continue
        pairs[name] = value
    return '; '.join(f'{k}={v}' for k, v in pairs.items())


def _find_cookie_for_site(
    slug: str,
    homepage: str,
    site_cfg: dict[str, Any],
    cookies_map: dict[str, Any],
) -> str:
    inline = site_cfg.get('cookie') or site_cfg.get('cookies')
    if isinstance(inline, (str, list)):
        hdr = _cookie_items_to_header(inline)
        if hdr:
            return hdr
    if not isinstance(cookies_map, dict):
        return ''

    host = _norm_host(homepage)
    host_parts = host.split('.') if host else []
    root_domain = '.'.join(host_parts[-2:]) if len(host_parts) >= 2 else host

    # Direct key matches first (site slug or exact host)
    for key in (slug, slug.lower(), host, f'www.{host}' if host else '', root_domain):
        if key and key in cookies_map:
            hdr = _cookie_items_to_header(cookies_map[key])
            if hdr:
                return hdr

    # Fallback: match by normalized domain key or cookie item domain
    collected: list[dict[str, Any]] = []
    for k, val in cookies_map.items():
        kh = _norm_host(str(k))
        if host and kh and (kh == host or host.endswith('.' + kh) or kh.endswith('.' + root_domain)):
            hdr = _cookie_items_to_header(val)
            if hdr:
                return hdr
        if isinstance(val, list) and host:
            for item in val:
                if not isinstance(item, dict):
                    continue
                dom = _norm_host(str(item.get('domain') or ''))
                if dom and (dom == host or host.endswith('.' + dom)):
                    collected.append(item)
    return _cookie_items_to_header(collected)


def _extract_snapshot(site_id: str, adapter: str, raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    uploaded = raw.get('uploaded') if raw.get('uploaded') is not None else raw.get('trueUploaded')
    downloaded = raw.get('downloaded') if raw.get('downloaded') is not None else raw.get('trueDownloaded')
    bonus = raw.get('bonus')
    bph = raw.get('bonusPerHour') if raw.get('bonusPerHour') is not None else raw.get('bonus_per_hour')
    if uploaded is None and downloaded is None and bonus is None and not raw.get('name'):
        return None
    up_val = parse_size_bytes(uploaded) if uploaded is not None else None
    dl_val = parse_size_bytes(downloaded) if downloaded is not None else None
    ratio = parse_number(raw.get('ratio'))
    if ratio is None and up_val is not None and dl_val and dl_val > 0:
        ratio = round(up_val / dl_val, 3)
    ts = raw.get('updateAt') or raw.get('lastAccessAt') or raw.get('synced_at') or raw.get('time')
    if isinstance(ts, (int, float)) and ts > 0:
        sec = ts / 1000.0 if ts > 1e12 else ts
        synced_at = datetime.fromtimestamp(sec, tz=timezone.utc).isoformat(timespec='seconds')
    elif isinstance(ts, str) and ts.strip():
        synced_at = ts.strip()
    else:
        synced_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    return {
        'site_id': site_id,
        'adapter': adapter,
        'username': str(raw.get('name') or raw.get('username') or ''),
        'uid': str(raw.get('id') or raw.get('uid') or ''),
        'user_class': str(raw.get('levelName') or raw.get('user_class') or ''),
        'uploaded': up_val,
        'downloaded': dl_val,
        'ratio': ratio,
        'bonus': parse_number(bonus),
        'bonus_per_hour': parse_number(bph),
        'seeding': int(parse_number(raw.get('seeding')) or 0) if raw.get('seeding') is not None else None,
        'seeding_size': parse_size_bytes(raw.get('seedingSize') or raw.get('seeding_size'))
        if (raw.get('seedingSize') is not None or raw.get('seeding_size') is not None)
        else None,
        'leeching': int(parse_number(raw.get('leeching')) or 0) if raw.get('leeching') is not None else None,
        'unread_messages': int(parse_number(raw.get('messageCount') or raw.get('unread_messages')) or 0),
        'hnr_warning': int(parse_number(raw.get('hnrUnsatisfied') or raw.get('hnr_warning')) or 0),
        'synced_at': synced_at,
        'error': '',
    }


def _read_zip_json_members(raw_bytes: bytes) -> dict[str, Any]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError('无法解析 ZIP 备份文件，请确认上传的是完整的 PTD 备份压缩包') from exc

    parsed: dict[str, Any] = {}
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.file_size > MAX_MEMBER_BYTES:
                raise ValueError(f'备份包内文件 {info.filename} 超过 16 MiB 上限')
            base = info.filename.rsplit('/', 1)[-1].lower()
            if base.endswith('.enc') or base.endswith('.aes'):
                raise ValueError('检测到加密的 PTD 备份文件，请在 PT-Depiler 导出时关闭备份加密后重新导入')
            if not base.endswith('.json'):
                continue
            data = zf.read(info)
            try:
                obj = json.loads(data.decode('utf-8-sig'))
            except (UnicodeDecodeError, json.JSONDecodeError):
                if base in ('metadata.json', 'cookies.json', 'options.json'):
                    raise ValueError(
                        '检测到已加密或非明文 JSON 的 PTD 备份文件，请在 PT-Depiler 导出时关闭加密后重新导入'
                    ) from None
                continue
            parsed[base] = obj
    manifest = parsed.get('manifest.json')
    if isinstance(manifest, dict) and (manifest.get('encrypted') or manifest.get('encryption') or manifest.get('cipher')):
        raise ValueError('检测到加密的 PTD 备份文件，请在 PT-Depiler 导出时关闭备份加密后重新导入')
    return parsed


def parse_ptd_backup(raw_bytes: bytes, filename: str = '') -> dict[str, Any]:
    """Parse a PT-Depiler (.zip / .json) or PT-Plugin-Plus (.json) backup into normalized site records."""
    if not raw_bytes:
        raise ValueError('上传的备份文件为空')
    if len(raw_bytes) > MAX_BACKUP_BYTES:
        raise ValueError('备份文件超过 20 MiB 大小限制')

    metadata: dict[str, Any] = {}
    cookies_map: dict[str, Any] = {}
    userinfo_map: dict[str, Any] = {}

    is_zip = raw_bytes[:2] == b'PK' or filename.lower().endswith('.zip')
    if is_zip:
        members = _read_zip_json_members(raw_bytes)
        if not members:
            raise ValueError('压缩包内未找到有效的 JSON 配置文件（metadata.json / cookies.json / options.json）')
        metadata = members.get('metadata.json') or members.get('options.json') or members.get('backup.json') or {}
        cookies_map = members.get('cookies.json') or {}
        userinfo_map = members.get('userinfo.json') or members.get('lastuserinfo.json') or {}
        if not metadata and isinstance(members.get('sites.json'), (dict, list)):
            metadata = {'sites': members['sites.json']}
    else:
        try:
            root = json.loads(raw_bytes.decode('utf-8-sig'))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError('无法解析 JSON 备份文件，请确认文件未加密且格式正确') from exc
        if not isinstance(root, dict):
            raise ValueError('不支持的备份 JSON 结构')
        if root.get('encrypted') or root.get('cipher'):
            raise ValueError('检测到加密的 PTD 备份文件，请在 PT-Depiler 导出时关闭加密后重新导入')
        metadata = root.get('metadata') if isinstance(root.get('metadata'), dict) else root
        cookies_map = root.get('cookies') if isinstance(root.get('cookies'), dict) else {}
        userinfo_map = (
            root.get('userInfo') if isinstance(root.get('userInfo'), dict)
            else (root.get('lastUserInfo') if isinstance(root.get('lastUserInfo'), dict) else {})
        )

    raw_sites = metadata.get('sites') if isinstance(metadata, dict) else None
    site_items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_sites, dict):
        for k, v in raw_sites.items():
            if isinstance(v, dict):
                site_items.append((str(k), v))
    elif isinstance(raw_sites, list):
        for v in raw_sites:
            if isinstance(v, dict):
                slug = str(v.get('id') or v.get('schema') or v.get('host') or v.get('name') or '')
                site_items.append((slug, v))

    # Allow importing a cookies.json-only file as well
    if not site_items and isinstance(cookies_map, dict) and cookies_map:
        for k in cookies_map:
            site_items.append((str(k), {'url': str(k) if '.' in str(k) else ''}))

    if not site_items:
        raise ValueError('备份文件中未找到任何站点配置（sites）或 Cookie 记录')

    site_name_map = metadata.get('siteNameMap') if isinstance(metadata, dict) and isinstance(metadata.get('siteNameMap'), dict) else {}
    last_userinfo_map = metadata.get('lastUserInfo') if isinstance(metadata, dict) and isinstance(metadata.get('lastUserInfo'), dict) else {}

    host_index = _build_host_index()
    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for slug, cfg in site_items:
        raw_url = str(cfg.get('url') or cfg.get('homepage') or cfg.get('host') or '').strip()
        if raw_url and '://' not in raw_url and '.' in raw_url:
            raw_url = 'https://' + raw_url
        matched_id = _match_site_id(slug, raw_url, host_index)
        meta = BY_ID.get(matched_id, {}) if matched_id else {}

        homepage = public_site_url(raw_url) or (site_homepage(matched_id) if matched_id else '')
        site_id = matched_id or f'local:{uuid.uuid5(uuid.NAMESPACE_URL, homepage or slug).hex}'
        if site_id in seen_ids:
            continue
        seen_ids.add(site_id)

        mapped_name = str(site_name_map.get(slug) or '').strip()
        name = str(cfg.get('name') or mapped_name or meta.get('name') or slug or _norm_host(homepage) or site_id).strip()
        groups = cfg.get('groups')
        category = str(groups[0]).strip()[:40] if isinstance(groups, list) and groups and isinstance(groups[0], str) else ''
        offline = bool(cfg.get('isOffline') or cfg.get('offline'))
        enabled = not offline

        api_key = _extract_api_key(cfg)
        cookie = _find_cookie_for_site(slug, homepage, cfg, cookies_map)
        user_agent = str(cfg.get('userAgent') or cfg.get('user_agent') or '').strip()
        att_path = str(cfg.get('attendancePath') or cfg.get('attendance_path') or '').strip()
        adapter_mode = infer_adapter_mode(site_id, homepage, 'auto')

        # Match latest userInfo snapshot (PTD 2.x stores latest in metadata.lastUserInfo and daily history in userInfo.json)
        raw_snap = (
            last_userinfo_map.get(slug)
            or last_userinfo_map.get(site_id)
            or last_userinfo_map.get(site_id.removeprefix('ptd:'))
        )
        if not isinstance(raw_snap, dict) and isinstance(userinfo_map, dict):
            cand = userinfo_map.get(slug) or userinfo_map.get(site_id) or userinfo_map.get(site_id.removeprefix('ptd:'))
            if isinstance(cand, dict):
                if 'lastUserInfo' in cand and isinstance(cand['lastUserInfo'], dict):
                    raw_snap = cand['lastUserInfo']
                elif any(k in cand for k in ('uploaded', 'downloaded', 'bonus', 'name')):
                    raw_snap = cand
                else:
                    date_keys = sorted(k for k, v in cand.items() if isinstance(v, dict))
                    if date_keys:
                        raw_snap = cand[date_keys[-1]]
        snapshot = _extract_snapshot(site_id, adapter_mode, raw_snap)

        entries.append({
            'site_id': site_id,
            'slug': slug,
            'name': name[:256],
            'homepage': homepage[:1024],
            'category': category,
            'enabled': enabled,
            'auth_mode': 'auto',
            'detected_mode': adapter_mode,
            'api_key': api_key,
            'cookie': cookie,
            'user_agent': user_agent[:512],
            'attendance_path': att_path[:256],
            'snapshot': snapshot,
        })

    return {'sites': entries}
