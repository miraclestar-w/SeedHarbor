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
SECRET_FIELDS = ('qb_password', 'transmission_password', 'ssh_password')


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


def save_passwords(data_dir: Path, connection) -> None:
    store_path = Path(data_dir) / STORE_FILE
    payload = {}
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
    if not payload:
        store_path.unlink(missing_ok=True)
        return
    key = _load_or_create_key(data_dir)
    encrypted = Fernet(key).encrypt(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
    _atomic_write_bytes(store_path, encrypted)
