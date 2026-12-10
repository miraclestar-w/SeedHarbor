"""Notification delivery (Bark) with encrypted key handling and non-blocking dispatch."""
from __future__ import annotations

import threading
import time
from urllib.parse import urlsplit

import httpx

from .models import NotificationSettings


def mask_bark_url(url: str) -> str:
    raw = str(url or '').strip().rstrip('/')
    if not raw:
        return ''
    try:
        parsed = urlsplit(raw)
        base = f"{parsed.scheme}://{parsed.netloc}"
        parts = [p for p in parsed.path.split('/') if p]
        if not parts:
            return base
        masked = parts[:-1] + ['••••••']
        return base + '/' + '/'.join(masked)
    except ValueError:
        return '••••••'


def _redact_error(exc: Exception, bark_url: str) -> str:
    msg = str(exc) or type(exc).__name__
    if bark_url:
        msg = msg.replace(bark_url, mask_bark_url(bark_url))
        tail = bark_url.rstrip('/').rsplit('/', 1)[-1]
        if tail and len(tail) >= 6:
            msg = msg.replace(tail, '••••••')
    return msg[:300]


def send_bark(settings: NotificationSettings, *, title: str, body: str, is_error: bool = False, client_factory=httpx.Client) -> dict:
    url = str(settings.bark_url or '').strip().rstrip('/')
    if not url:
        raise ValueError('请先填写 Bark 推送地址（含 Device Key）')
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Bark 推送地址格式无效，请填写 http(s)://.../DeviceKey')
    if not parsed.path.strip('/'):
        raise ValueError('Bark 推送地址缺少 Device Key，例如 https://api.day.app/你的Key')

    payload = {
        'title': str(title or 'SeedHarbor')[:120],
        'body': str(body or '')[:800],
        'group': (settings.bark_group or 'SeedHarbor').strip()[:64] or 'SeedHarbor',
    }
    if settings.bark_sound.strip():
        payload['sound'] = settings.bark_sound.strip()[:40]
    if is_error and settings.bark_urgent_on_error:
        payload['level'] = 'timeSensitive'

    try:
        with client_factory(
            timeout=httpx.Timeout(6.0, connect=4.0),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            resp = client.post(url, json=payload)
    except Exception as exc:
        raise RuntimeError(f'Bark 推送连接失败：{_redact_error(exc, url)}') from None

    if resp.status_code != 200:
        raise RuntimeError(f'Bark 服务返回 HTTP {resp.status_code}，请检查推送地址或 Key 是否有效')
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get('code') not in (None, 200):
            raise RuntimeError(f'Bark 推送被拒绝（code={data.get("code")}）')
    except ValueError:
        pass
    return {'ok': True, 'sent_at': time.time()}


class Notifier:
    """Thread-safe non-blocking notification dispatcher with last-delivery status."""

    def __init__(self, client_factory=httpx.Client):
        self._client_factory = client_factory
        self._lock = threading.Lock()
        self.last_sent_at: float = 0.0
        self.last_error: str = ''
        self.last_title: str = ''

    def status(self) -> dict:
        with self._lock:
            return {
                'last_sent_at': self.last_sent_at,
                'last_error': self.last_error,
                'last_title': self.last_title,
            }

    def should_notify(self, settings: NotificationSettings, event: str, *, is_error: bool = False) -> bool:
        if not settings or not settings.bark_enabled or not str(settings.bark_url or '').strip():
            return False
        if is_error:
            return bool(settings.notify_on_error)
        if event == 'cleanup':
            return bool(settings.notify_cleanup_done)
        if event == 'transfer':
            return bool(settings.notify_transfer_done)
        if event == 'move':
            return bool(settings.notify_move_done)
        if event == 'scan':
            return bool(settings.notify_scan_done)
        return False

    def send_test(self, settings: NotificationSettings) -> dict:
        result = send_bark(
            settings,
            title='SeedHarbor 测试通知',
            body='Bark 通知配置成功！重要任务完成或出现异常时将自动提醒。',
            is_error=False,
            client_factory=self._client_factory,
        )
        with self._lock:
            self.last_sent_at = result['sent_at']
            self.last_error = ''
            self.last_title = 'SeedHarbor 测试通知'
        return result

    def dispatch(self, settings: NotificationSettings, event: str, *, title: str, body: str, is_error: bool = False, sync: bool = False) -> bool:
        if not self.should_notify(settings, event, is_error=is_error):
            return False
        snapshot = settings.model_copy(deep=True)

        def _deliver():
            try:
                res = send_bark(snapshot, title=title, body=body, is_error=is_error, client_factory=self._client_factory)
                with self._lock:
                    self.last_sent_at = res['sent_at']
                    self.last_error = ''
                    self.last_title = title
            except Exception as exc:
                with self._lock:
                    self.last_error = _redact_error(exc, snapshot.bark_url)
                    self.last_title = title

        if sync:
            _deliver()
        else:
            threading.Thread(target=_deliver, daemon=True).start()
        return True
