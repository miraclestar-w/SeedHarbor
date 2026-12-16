"""Encrypted local persistence for downloader and SSH passwords.

Passwords are never written to connection.json, returned to the browser, or
included in settings exports. They are stored separately in DATA/credentials.enc
encrypted with a user-private 0600 Fernet key so desktop and Docker restarts do
not require re-entering credentials on every launch.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets

from cryptography.fernet import Fernet, InvalidToken

KEY_FILE = '.credentials.key'
STORE_FILE = 'credentials.enc'
SECRET_FIELDS = ('qb_password', 'transmission_password', 'ssh_password', 'bark_url')


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.parent / f'.{path.name}.{secrets.token_hex(6)}.tmp'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, 'O_NOFOLLOW'):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(temp, flags, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _load_or_create_key(data_dir: Path) -> bytes:
    key_path = Path(data_dir) / KEY_FILE
    try:
        raw = key_path.read_bytes().strip()
        Fernet(raw)
        return raw
    except (OSError, ValueError):
        pass
    key = Fernet.generate_key()
    _atomic_write_bytes(key_path, key)
    return key


def load_passwords(data_dir: Path) -> dict[str, str]:
    store_path = Path(data_dir) / STORE_FILE
    key_path = Path(data_dir) / KEY_FILE
    if not store_path.is_file() or not key_path.is_file():
        return {}
    try:
        key = key_path.read_bytes().strip()
        token = store_path.read_bytes().strip()
        payload = json.loads(Fernet(key).decrypt(token).decode('utf-8'))
    except (OSError, ValueError, InvalidToken):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        k: v
        for k, v in payload.items()
        if (k in SECRET_FIELDS or k.startswith('extra_dl:') or k.startswith('extra_ssh:'))
        and isinstance(v, str) and v
    }


def _write_payload(data_dir: Path, payload: dict[str, str]) -> None:
    store_path = Path(data_dir) / STORE_FILE
    clean = {k: v for k, v in payload.items() if isinstance(v, str) and v}
    if not clean:
        store_path.unlink(missing_ok=True)
        return
    key = _load_or_create_key(data_dir)
    encrypted = Fernet(key).encrypt(json.dumps(clean, ensure_ascii=False).encode('utf-8'))
    _atomic_write_bytes(store_path, encrypted)


def save_passwords(data_dir: Path, connection) -> None:
    existing = load_passwords(data_dir)
    payload = {}
    if existing.get('bark_url'):
        payload['bark_url'] = existing['bark_url']
    if getattr(connection, 'qb_enabled', False) and getattr(connection, 'qb_password', ''):
        payload['qb_password'] = connection.qb_password
    if getattr(connection, 'transmission_enabled', False) and getattr(connection, 'transmission_password', ''):
        payload['transmission_password'] = connection.transmission_password
    if getattr(connection, 'ssh_enabled', False) and getattr(connection, 'ssh_password', ''):
        payload['ssh_password'] = connection.ssh_password
    for dl in getattr(connection, 'extra_downloaders', ()) or ():
        if dl.enabled and dl.password:
            payload[f'extra_dl:{dl.id}'] = dl.password
    for host in getattr(connection, 'extra_ssh_hosts', ()) or ():
        if host.enabled and host.password:
            payload[f'extra_ssh:{host.id}'] = host.password
    _write_payload(data_dir, payload)


def save_notification_secret(data_dir: Path, bark_url: str) -> None:
    payload = load_passwords(data_dir)
    clean = str(bark_url or '').strip().rstrip('/')
    if clean:
        payload['bark_url'] = clean
    else:
        payload.pop('bark_url', None)
    _write_payload(data_dir, payload)


SITE_STORE_FILE = 'site-credentials.enc'
SITE_AUTH_MODES = ('auto', 'mteam', 'rousipro', 'unit3d_api', 'gazelle_api', 'nexusphp', 'torznab')


def load_site_credentials(data_dir: Path) -> dict[str, dict[str, str]]:
    store_path = Path(data_dir) / SITE_STORE_FILE
    key_path = Path(data_dir) / KEY_FILE
    if not store_path.is_file() or not key_path.is_file():
        return {}
    try:
        key = key_path.read_bytes().strip()
        token = store_path.read_bytes().strip()
        payload = json.loads(Fernet(key).decrypt(token).decode('utf-8'))
    except (OSError, ValueError, InvalidToken):
        return {}
    if not isinstance(payload, dict):
        return {}
    result: dict[str, dict[str, str]] = {}
    for site_id, raw in payload.items():
        if not isinstance(site_id, str) or not site_id or not isinstance(raw, dict):
            continue
        mode = str(raw.get('auth_mode') or 'auto').strip()
        if mode not in SITE_AUTH_MODES:
            mode = 'auto'
        clean = {
            'auth_mode': mode,
            'api_key': str(raw.get('api_key') or '').strip(),
            'cookie': str(raw.get('cookie') or '').strip(),
            'user_agent': str(raw.get('user_agent') or '').strip(),
            'attendance_path': str(raw.get('attendance_path') or '').strip(),
        }
        if clean['api_key'] or clean['cookie'] or clean['attendance_path'] or mode != 'auto':
            result[site_id] = clean
    return result


def _write_site_payload(data_dir: Path, payload: dict[str, dict[str, str]]) -> None:
    store_path = Path(data_dir) / SITE_STORE_FILE
    if not payload:
        store_path.unlink(missing_ok=True)
        return
    key = _load_or_create_key(data_dir)
    encrypted = Fernet(key).encrypt(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
    _atomic_write_bytes(store_path, encrypted)


def save_site_credential(
    data_dir: Path,
    site_id: str,
    *,
    auth_mode: str = 'auto',
    api_key: str | None = None,
    cookie: str | None = None,
    user_agent: str | None = None,
    attendance_path: str | None = None,
    clear: bool = False,
) -> dict[str, dict[str, str]]:
    clean_id = str(site_id or '').strip()
    if not clean_id:
        raise ValueError('站点 ID 不能为空')
    existing = load_site_credentials(data_dir)
    if clear:
        existing.pop(clean_id, None)
        _write_site_payload(data_dir, existing)
        return existing

    prev = existing.get(clean_id, {})
    mode = str(auth_mode or prev.get('auth_mode') or 'auto').strip()
    if mode not in SITE_AUTH_MODES:
        raise ValueError('不支持的站点接入协议')

    next_entry = {
        'auth_mode': mode,
        'api_key': prev.get('api_key', '') if api_key is None else str(api_key).strip(),
        'cookie': prev.get('cookie', '') if cookie is None else str(cookie).strip(),
        'user_agent': prev.get('user_agent', '') if user_agent is None else str(user_agent).strip(),
        'attendance_path': (
            prev.get('attendance_path', '') if attendance_path is None else str(attendance_path).strip()
        ),
    }
    if not next_entry['api_key'] and not next_entry['cookie']:
        existing.pop(clean_id, None)
    else:
        existing[clean_id] = next_entry
    _write_site_payload(data_dir, existing)
    return existing


def site_credential_summaries(data_dir: Path) -> dict[str, dict[str, object]]:
    creds = load_site_credentials(data_dir)
    return {
        site_id: {
            'configured': bool(item.get('api_key') or item.get('cookie')),
            'auth_mode': item.get('auth_mode', 'auto'),
            'has_api_key': bool(item.get('api_key')),
            'has_cookie': bool(item.get('cookie')),
            'attendance_path': item.get('attendance_path', ''),
        }
        for site_id, item in creds.items()
    }
