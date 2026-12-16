"""Site protocol adapters for account sync, daily attendance, and multi-site search."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
import re
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit
import xml.etree.ElementTree as ET

import httpx

from .sites import BY_ID, public_site_url, site_homepage

DEFAULT_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)

UNIT3D_SLUGS = {
    'aither', 'animelovers', 'asiancinema', 'aura4k', 'blutopia', 'concertos',
    'desitorrents', 'dreadvault', 'generationfree', 'huno', 'infinityhd',
    'retromoviesclub', 'seedcore', 'zenith',
}
GAZELLE_API_SLUGS = {
    'alpharatio', 'bemaniso', 'brokenstones', 'dicmusic', 'gazellegames',
    'greatposterwall', 'jpopsuki', 'libble', 'lztr', 'notwhatcd', 'orpheus', 'redacted',
}
TORZNAB_SLUGS = {'magnetz', 'pandacd', 'pornotorrent', 'tr4ker'}

_SIZE_UNITS = {
    'B': 1, 'KB': 1000, 'MB': 1000**2, 'GB': 1000**3, 'TB': 1000**4, 'PB': 1000**5,
    'KIB': 1024, 'MIB': 1024**2, 'GIB': 1024**3, 'TIB': 1024**4, 'PIB': 1024**5,
}


class SiteAdapterError(RuntimeError):
    """Sanitized site operation error."""


@dataclass
class AccountSnapshot:
    site_id: str
    adapter: str
    username: str = ''
    uid: str = ''
    user_class: str = ''
    uploaded: int | None = None
    downloaded: int | None = None
    ratio: float | None = None
    bonus: float | None = None
    bonus_per_hour: float | None = None
    seeding: int | None = None
    seeding_size: int | None = None
    leeching: int | None = None
    unread_messages: int = 0
    hnr_warning: int = 0
    synced_at: str = ''
    error: str = ''

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CheckinResult:
    site_id: str
    adapter: str
    status: str
    message: str
    bonus_delta: float | None = None
    checked_at: str = ''

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SearchTorrent:
    site_id: str
    site_name: str
    torrent_id: str
    title: str
    subtitle: str = ''
    category: str = ''
    size: int = 0
    seeders: int = 0
    leechers: int = 0
    snatched: int = 0
    published_at: str = ''
    discount: str = 'NORMAL'
    is_free: bool = False
    details_url: str = ''
    download_token: str = ''
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def parse_size_bytes(raw: Any) -> int:
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    text = str(raw or '').strip().replace(',', '')
    if not text:
        return 0
    if re.fullmatch(r'\d+(?:\.\d+)?', text):
        return max(0, int(float(text)))
    m = re.search(r'([\d.]+)\s*([KMGTPE]?i?B)', text, re.I)
    if not m:
        return 0
    return max(0, int(float(m.group(1)) * _SIZE_UNITS.get(m.group(2).upper(), 1)))


def parse_number(raw: Any) -> float | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip().replace(',', '')
    if text in ('Inf.', '∞', '---', '--', '-'):
        return None
    m = re.search(r'-?\d+(?:\.\d+)?', text)
    return float(m.group(0)) if m else None


def infer_adapter_mode(site_id: str, homepage: str = '', configured_mode: str = 'auto') -> str:
    if configured_mode and configured_mode != 'auto':
        return configured_mode
    slug = (site_id[4:] if site_id.startswith('ptd:') else site_id).lower()
    host = (urlsplit(homepage).hostname or '').lower()
    if slug == 'mteam' or 'm-team.' in host:
        return 'mteam'
    if slug in ('rousipro', 'rousi') or 'rousi.' in host:
        return 'rousipro'
    if slug in UNIT3D_SLUGS:
        return 'unit3d_api'
    if slug in GAZELLE_API_SLUGS:
        return 'gazelle_api'
    if slug in TORZNAB_SLUGS or '/api' in urlsplit(homepage).path.lower():
        return 'torznab'
    return 'nexusphp'


def resolve_site_base_url(site_id: str, homepage: str = '') -> str:
    candidate = homepage.strip() or site_homepage(site_id)
    cleaned = public_site_url(candidate)
    if not cleaned:
        raise SiteAdapterError('站点主页地址无效，请先在站点管理中配置 HTTPS 主页')
    return cleaned.rstrip('/') + '/'


class _TableDOMParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.rows: list[list[dict[str, Any]]] = []
        self._in_tr = False
        self._in_cell = False
        self._cell_tag = ''
        self._cell_text: list[str] = []
        self._cell_links: list[tuple[str, str, str]] = []
        self._cell_imgs: list[tuple[str, str, str]] = []
        self._cur_row: list[dict[str, Any]] = []
        self._in_a = False
        self._a_href = ''
        self._a_title = ''
        self._a_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or '') for k, v in attrs}
        t = tag.lower()
        if t == 'tr':
            self._in_tr = True
            self._cur_row = []
        elif t in ('td', 'th') and self._in_tr:
            self._in_cell = True
            self._cell_tag = t
            self._cell_text = []
            self._cell_links = []
            self._cell_imgs = []
        elif t == 'a':
            self._in_a = True
            self._a_href = attr_map.get('href', '')
            self._a_title = attr_map.get('title', '')
            self._a_text = []
        elif t == 'img' and self._in_cell:
            self._cell_imgs.append((attr_map.get('class', ''), attr_map.get('alt', ''), attr_map.get('title', '')))

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._a_text.append(data)
        if self._in_cell:
            self._cell_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == 'a' and self._in_a:
            text = ' '.join(''.join(self._a_text).split())
            self.links.append((self._a_href, text))
            if self._in_cell:
                self._cell_links.append((self._a_href, text, self._a_title))
            self._in_a = False
        elif t in ('td', 'th') and self._in_cell:
            self._cur_row.append({
                'tag': self._cell_tag,
                'text': ' '.join(''.join(self._cell_text).split()),
                'links': self._cell_links,
                'imgs': self._cell_imgs,
            })
            self._in_cell = False
        elif t == 'tr' and self._in_tr:
            if self._cur_row:
                self.rows.append(self._cur_row)
            self._in_tr = False


class BaseSiteAdapter:
    adapter_name = 'base'
    _rate_lock = threading.Lock()
    _last_hit: dict[str, float] = {}
    min_interval_sec = 0.6

    def __init__(
        self,
        site_id: str,
        site_name: str,
        base_url: str,
        credential: dict[str, str],
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.site_id = site_id
        self.site_name = site_name
        self.base_url = base_url.rstrip('/') + '/'
        self.credential = credential
        self.transport = transport
        self.timeout = timeout

    def _allowed_hosts(self) -> set[str]:
        host = (urlsplit(self.base_url).hostname or '').lower()
        hosts = {host}
        if host.startswith('www.'):
            hosts.add(host[4:])
        return hosts

    def _throttle(self) -> None:
        if self.transport is not None:
            return
        with self._rate_lock:
            now = time.monotonic()
            prev = self._last_hit.get(self.site_id, 0.0)
            wait = self.min_interval_sec - (now - prev)
            if wait > 0:
                time.sleep(wait)
            self._last_hit[self.site_id] = time.monotonic()

    def _default_headers(self) -> dict[str, str]:
        return {'User-Agent': self.credential.get('user_agent') or DEFAULT_UA}

    def _request(
        self,
        method: str,
        url_or_path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        data_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        send_credentials: bool = True,
    ) -> httpx.Response:
        self._throttle()
        target = urljoin(self.base_url, url_or_path)
        allowed = self._allowed_hosts()
        headers = {**self._default_headers(), **(extra_headers or {})}

        with httpx.Client(timeout=self.timeout, follow_redirects=False, transport=self.transport) as client:
            for _hop in range(4):
                parsed = urlsplit(target)
                host = (parsed.hostname or '').lower()
                if parsed.scheme not in ('http', 'https') or host not in allowed:
                    raise SiteAdapterError('请求被安全策略拦截：跳转目标超出站点允许域名')
                req_headers = dict(headers) if send_credentials else {'User-Agent': headers['User-Agent']}
                try:
                    resp = client.request(
                        method, target, params=params, json=json_body, data=data_body, headers=req_headers,
                    )
                except httpx.TimeoutException as exc:
                    raise SiteAdapterError('站点请求超时，请检查网络或代理设置') from exc
                except httpx.HTTPError as exc:
                    raise SiteAdapterError(f'站点连接失败：{type(exc).__name__}') from exc

                if resp.status_code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get('location', '')
                    if not loc:
                        break
                    if 'login.php' in loc.lower() or '/login' in loc.lower():
                        raise SiteAdapterError('站点登录状态已失效，请重新填写 Cookie 或 Token')
                    target = urljoin(target, loc)
                    params = json_body = data_body = None
                    method = 'GET'
                    continue

                self._check_response_guard(resp)
                return resp
        raise SiteAdapterError('站点重定向次数过多')

    @staticmethod
    def _check_response_guard(resp: httpx.Response) -> None:
        cf_mitigated = resp.headers.get('cf-mitigated', '').lower()
        ct = resp.headers.get('content-type', '')
        body_head = resp.text[:2048] if ('text' in ct or not ct) else ''
        if cf_mitigated == 'challenge' or (
            resp.status_code in (403, 503)
            and ('Just a moment...' in body_head or 'cf-browser-verification' in body_head)
        ):
            raise SiteAdapterError('触发 Cloudflare 安全验证，请更新最新浏览器 Cookie 与 User-Agent 后重试')
        if resp.status_code in (401, 403):
            raise SiteAdapterError(f'站点鉴权失败（HTTP {resp.status_code}），请检查 API Key 或 Cookie')
        if resp.status_code >= 500:
            raise SiteAdapterError(f'站点服务器异常（HTTP {resp.status_code}）')

    def sync_account(self) -> AccountSnapshot:
        raise NotImplementedError

    def checkin(self) -> CheckinResult:
        return CheckinResult(
            site_id=self.site_id,
            adapter=self.adapter_name,
            status='unsupported',
            message='当前站点类型无需每日签到',
            checked_at=_now_iso(),
        )

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        raise NotImplementedError

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        raise NotImplementedError


class MTeamAdapter(BaseSiteAdapter):
    adapter_name = 'mteam'

    @property
    def api_base(self) -> str:
        parsed = urlsplit(self.base_url)
        parts = (parsed.hostname or '').split('.')
        if parts:
            parts[0] = 'api'
        netloc = '.'.join(parts) + (f':{parsed.port}' if parsed.port else '')
        return f'{parsed.scheme}://{netloc}/'

    def _allowed_hosts(self) -> set[str]:
        hosts = super()._allowed_hosts()
        api_host = (urlsplit(self.api_base).hostname or '').lower()
        if api_host:
            hosts.add(api_host)
        return hosts

    def _api_post(self, path: str, payload: dict[str, Any] | None = None, *, as_form: bool = False) -> Any:
        api_key = self.credential.get('api_key', '').strip()
        if not api_key:
            raise SiteAdapterError('请先填写 M-Team 存取令牌（x-api-key）')
        headers = {'x-api-key': api_key, 'origin': self.base_url.rstrip('/'), 'Accept': 'application/json'}
        url = urljoin(self.api_base, path.lstrip('/'))
        resp = self._request(
            'POST', url,
            json_body=None if as_form else (payload or {}),
            data_body=(payload or {}) if as_form else None,
            extra_headers=headers,
        )
        data = resp.json()
        if str(data.get('code', '')) != '0' and data.get('message') != 'SUCCESS':
            raise SiteAdapterError(f"M-Team 接口返回异常：{data.get('message') or data.get('code') or '未知错误'}")
        return data.get('data')

    def sync_account(self) -> AccountSnapshot:
        profile = self._api_post('/api/member/profile') or {}
        uid = str(profile.get('id') or '')
        mc = profile.get('memberCount') or {}
        uploaded = int(parse_number(mc.get('uploaded')) or 0)
        downloaded = int(parse_number(mc.get('downloaded')) or 0)
        ratio = round(uploaded / downloaded, 3) if downloaded > 0 else None

        peer_stats = self._api_post('/api/tracker/myPeerStatistics', {'uid': uid} if uid else {}) or {}
        seeding = int(parse_number(peer_stats.get('seederCount')) or 0)
        if seeding == 0:
            peer_status = self._api_post('/api/tracker/myPeerStatus') or {}
            seeding = int(parse_number(peer_status.get('seeder')) or 0)

        seeding_stats = self._api_post('/api/member/seedingStats', {'userid': uid} if uid else {}) or {}
        bonus_info = self._api_post('/api/tracker/mybonus') or {}
        notify_info = self._api_post('/api/msg/notify/statistic') or {}
        formula = bonus_info.get('formulaParams') or {}

        return AccountSnapshot(
            site_id=self.site_id,
            adapter=self.adapter_name,
            username=str(profile.get('username') or ''),
            uid=uid,
            user_class=str(profile.get('role') or ''),
            uploaded=uploaded,
            downloaded=downloaded,
            ratio=ratio,
            bonus=parse_number(mc.get('bonus')),
            bonus_per_hour=parse_number(formula.get('finalBs')),
            seeding=seeding,
            seeding_size=int(parse_number(seeding_stats.get('seedingSizeOver72h')) or 0),
            leeching=int(parse_number(peer_stats.get('leecherCount')) or 0),
            unread_messages=int(parse_number(notify_info.get('unMake')) or 0),
            synced_at=_now_iso(),
        )

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        body: dict[str, Any] = {'mode': 'normal', 'keyword': query, 'pageNumber': 1, 'pageSize': min(max(limit, 10), 100)}
        if free_only:
            body['discount'] = 'FREE'
        data = self._api_post('/api/torrent/search', body) or {}
        rows = data.get('data') if isinstance(data, dict) else []
        results: list[SearchTorrent] = []
        for row in (rows or [])[:limit]:
            tid = str(row.get('id') or '')
            if not tid:
                continue
            status = row.get('status') or {}
            promo = status.get('promotionRule') or {}
            raw_disc = str(promo.get('discount') or status.get('discount') or 'NORMAL').upper()
            if status.get('mallSingleFree'):
                raw_disc = 'FREE'
            disc_label = (
                '2XFREE' if '2X' in raw_disc and 'FREE' in raw_disc
                else 'FREE' if 'FREE' in raw_disc
                else '50%' if '50' in raw_disc
                else '30%' if '70' in raw_disc
                else '2X' if '2X' in raw_disc
                else 'NORMAL'
            )
            is_free = disc_label in ('FREE', '2XFREE')
            if free_only and not is_free:
                continue
            results.append(SearchTorrent(
                site_id=self.site_id, site_name=self.site_name, torrent_id=tid,
                title=str(row.get('name') or ''), subtitle=str(row.get('smallDescr') or ''),
                category=str(row.get('category') or ''), size=parse_size_bytes(row.get('size')),
                seeders=int(parse_number(status.get('seeders')) or 0),
                leechers=int(parse_number(status.get('leechers')) or 0),
                snatched=int(parse_number(status.get('timesCompleted')) or 0),
                published_at=str(row.get('createdDate') or ''), discount=disc_label, is_free=is_free,
                details_url=urljoin(self.base_url, f'detail/{tid}'), download_token=f'mteam:{tid}',
                tags=[str(t) for t in (row.get('labelsNew') or []) if t],
            ))
        return results

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        tid = download_token.split(':', 1)[-1]
        url = self._api_post('/api/torrent/genDlToken', {'id': tid}, as_form=True)
        if not isinstance(url, str) or not url.startswith(('http://', 'https://')):
            raise SiteAdapterError('未能获取 M-Team 签名下载链接')
        return {'mode': 'url', 'url': url}


class RousiProAdapter(BaseSiteAdapter):
    adapter_name = 'rousipro'

    def _api_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        token = self.credential.get('api_key', '').strip()
        if not token:
            raise SiteAdapterError('请先填写 Rousi Pro 个人 API Key（pgk_...）')
        resp = self._request('GET', path, params=params, extra_headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
        payload = resp.json()
        if int(payload.get('code', 0)) not in (0, 200):
            raise SiteAdapterError(f"Rousi Pro 接口错误：{payload.get('message') or payload.get('code')}")
        return payload.get('data') or {}

    def sync_account(self) -> AccountSnapshot:
        profile = self._api_get('/api/v1/profile')
        sl = profile.get('seeding_leeching_data') or {}
        bonus_per_hour = None
        try:
            reward = self._api_get('/api/v1/seeding-reward')
            bonus_per_hour = parse_number(reward.get('total_reward'))
        except SiteAdapterError:
            pass
        return AccountSnapshot(
            site_id=self.site_id, adapter=self.adapter_name,
            username=str(profile.get('username') or ''), uid=str(profile.get('id') or ''),
            user_class=str(profile.get('level_text') or profile.get('level') or ''),
            uploaded=int(parse_number(profile.get('uploaded')) or 0),
            downloaded=int(parse_number(profile.get('downloaded')) or 0),
            ratio=parse_number(profile.get('ratio')), bonus=parse_number(profile.get('karma')),
            bonus_per_hour=bonus_per_hour,
            seeding=int(parse_number(sl.get('seeding_count')) or 0),
            seeding_size=int(parse_number(sl.get('seeding_size')) or 0),
            leeching=int(parse_number(sl.get('leeching_count')) or 0),
            synced_at=_now_iso(),
        )

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        data = self._api_get('/api/v1/torrents', {'page': 1, 'page_size': min(max(limit, 10), 100), 'keyword': query})
        rows = data.get('torrents') if isinstance(data, dict) else []
        promo_names = {1: 'NORMAL', 2: 'FREE', 3: '2X', 4: '2XFREE', 5: '50%', 6: '2X50%', 7: '30%'}
        results: list[SearchTorrent] = []
        for row in (rows or [])[:limit]:
            tid = str(row.get('id') or '')
            if not tid:
                continue
            promo = row.get('promotion') or {}
            ptype = int(promo.get('type') or 1) if promo.get('is_active') else 1
            disc = promo_names.get(ptype, 'NORMAL')
            is_free = disc in ('FREE', '2XFREE')
            if free_only and not is_free:
                continue
            results.append(SearchTorrent(
                site_id=self.site_id, site_name=self.site_name, torrent_id=tid,
                title=str(row.get('title') or ''), subtitle=str(row.get('subtitle') or ''),
                category=str(row.get('category_name') or row.get('category') or ''),
                size=parse_size_bytes(row.get('size')),
                seeders=int(parse_number(row.get('seeders')) or 0),
                leechers=int(parse_number(row.get('leechers')) or 0),
                snatched=int(parse_number(row.get('downloads')) or 0),
                published_at=str(row.get('created_at') or ''), discount=disc, is_free=is_free,
                details_url=urljoin(self.base_url, f'torrents/{tid}'), download_token=f'rousipro:{tid}',
            ))
        return results

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        tid = download_token.split(':', 1)[-1]
        detail = self._api_get(f'/api/v1/torrents/{tid}')
        url = str(detail.get('download_url') or '')
        if not url.startswith(('http://', 'https://')):
            raise SiteAdapterError('该种子未返回有效下载链接（可能需要购买或缺少 torrent:download 权限）')
        return {'mode': 'url', 'url': url}


class Unit3DApiAdapter(BaseSiteAdapter):
    adapter_name = 'unit3d_api'

    def _bearer_headers(self) -> dict[str, str]:
        token = self.credential.get('api_key', '').strip()
        if not token:
            raise SiteAdapterError('请先填写 Unit3D API Token')
        return {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}

    def sync_account(self) -> AccountSnapshot:
        resp = self._request('GET', '/api/profile', extra_headers=self._bearer_headers())
        payload = resp.json()
        data = payload.get('data') if isinstance(payload, dict) and isinstance(payload.get('data'), dict) else payload
        if not isinstance(data, dict) or not data.get('username'):
            raise SiteAdapterError('当前 Unit3D 站点未开放 /api/profile 账号同步接口')
        return AccountSnapshot(
            site_id=self.site_id, adapter=self.adapter_name,
            username=str(data.get('username') or ''), uid=str(data.get('id') or ''),
            user_class=str(data.get('group') or data.get('level') or ''),
            uploaded=int(parse_number(data.get('uploaded')) or 0),
            downloaded=int(parse_number(data.get('downloaded')) or 0),
            ratio=parse_number(data.get('ratio')), bonus=parse_number(data.get('seedbonus') or data.get('bonus')),
            seeding=int(parse_number(data.get('seeding')) or 0),
            leeching=int(parse_number(data.get('leeching')) or 0),
            synced_at=_now_iso(),
        )

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        params: dict[str, Any] = {'name': query, 'perPage': min(max(limit, 10), 100)}
        if free_only:
            params['free[]'] = 100
        resp = self._request('GET', '/api/torrents/filter', params=params, extra_headers=self._bearer_headers())
        payload = resp.json()
        rows = payload.get('data') if isinstance(payload, dict) else []
        results: list[SearchTorrent] = []
        for row in (rows or [])[:limit]:
            attrs = row.get('attributes') if isinstance(row.get('attributes'), dict) else row
            tid = str(row.get('id') or attrs.get('id') or '')
            if not tid:
                continue
            fl = str(attrs.get('freeleech') or '0%').strip()
            is_free = fl in ('100%', '100', 'true', 'True')
            double_up = bool(attrs.get('double_upload'))
            disc = '2XFREE' if is_free and double_up else ('FREE' if is_free else ('2X' if double_up else (fl if fl != '0%' else 'NORMAL')))
            if free_only and not is_free:
                continue
            results.append(SearchTorrent(
                site_id=self.site_id, site_name=self.site_name, torrent_id=tid,
                title=str(attrs.get('name') or ''), category=str(attrs.get('category') or ''),
                size=parse_size_bytes(attrs.get('size')),
                seeders=int(parse_number(attrs.get('seeders')) or 0),
                leechers=int(parse_number(attrs.get('leechers')) or 0),
                snatched=int(parse_number(attrs.get('times_completed')) or 0),
                published_at=str(attrs.get('created_at') or ''), discount=disc, is_free=is_free,
                details_url=urljoin(self.base_url, f'torrents/{tid}'), download_token=f'unit3d:{tid}',
            ))
        return results

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        tid = download_token.split(':', 1)[-1]
        resp = self._request('GET', f'/torrents/download/{tid}', extra_headers=self._bearer_headers())
        return {'mode': 'bytes', 'filename': f'{self.site_id}-{tid}.torrent', 'content': resp.content}


class GazelleApiAdapter(BaseSiteAdapter):
    adapter_name = 'gazelle_api'

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {'Accept': 'application/json'}
        api_key = self.credential.get('api_key', '').strip()
        cookie = self.credential.get('cookie', '').strip()
        if api_key:
            headers['Authorization'] = api_key
            headers['X-API-Key'] = api_key
        elif cookie:
            headers['Cookie'] = cookie
        else:
            raise SiteAdapterError('请先填写 Gazelle 站点的 API Key 或 Cookie')
        return headers

    def _ajax(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self._request('GET', '/ajax.php', params={'action': action, **(params or {})}, extra_headers=self._auth_headers())
        data = resp.json()
        if data.get('status') != 'success':
            raise SiteAdapterError(f"Gazelle API 错误：{data.get('error') or '请求失败'}")
        return data.get('response') or {}

    def sync_account(self) -> AccountSnapshot:
        info = self._ajax('index')
        uid = str(info.get('id') or '')
        stats = info.get('userstats') or {}
        notif = info.get('notifications') or {}
        ext_stats: dict[str, Any] = {}
        community: dict[str, Any] = {}
        if uid:
            user_detail = self._ajax('user', {'id': uid})
            ext_stats = user_detail.get('stats') or {}
            community = user_detail.get('community') or {}
        return AccountSnapshot(
            site_id=self.site_id, adapter=self.adapter_name,
            username=str(info.get('username') or ''), uid=uid, user_class=str(stats.get('class') or ''),
            uploaded=int(parse_number(stats.get('uploaded')) or 0),
            downloaded=int(parse_number(stats.get('downloaded')) or 0),
            ratio=parse_number(stats.get('ratio')),
            bonus=parse_number(stats.get('bonusPoints') or ext_stats.get('bonusPoints')),
            bonus_per_hour=parse_number(stats.get('bonusPointsPerHour') or stats.get('seedingBonusPointsPerHour') or ext_stats.get('bonusPointsPerHour')),
            seeding=int(parse_number(community.get('seeding')) or 0),
            seeding_size=int(parse_number(stats.get('seedingSize') or ext_stats.get('seedingSize')) or 0),
            leeching=int(parse_number(community.get('leeching')) or 0),
            unread_messages=int(parse_number(notif.get('messages')) or 0),
            synced_at=_now_iso(),
        )

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        resp = self._ajax('browse', {'searchstr': query})
        results: list[SearchTorrent] = []
        for group in resp.get('results') or []:
            torrents = group.get('torrents') if isinstance(group.get('torrents'), list) else [group]
            for item in torrents:
                tid = str(item.get('torrentId') or '')
                if not tid:
                    continue
                is_free = bool(item.get('isFreeleech') or item.get('isPersonalFreeleech'))
                if free_only and not is_free:
                    continue
                artist = f"{group['artist']} - " if group.get('artist') else ''
                gname = str(group.get('groupName') or '')
                title = f"{artist}{gname}" if 'torrents' in group else gname
                sub_parts = [item.get('format'), item.get('encoding'), item.get('media')]
                results.append(SearchTorrent(
                    site_id=self.site_id, site_name=self.site_name, torrent_id=tid,
                    title=title, subtitle=' / '.join(str(p) for p in sub_parts if p),
                    category=str(group.get('releaseType') or item.get('category') or ''),
                    size=parse_size_bytes(item.get('size')),
                    seeders=int(parse_number(item.get('seeders')) or 0),
                    leechers=int(parse_number(item.get('leechers')) or 0),
                    snatched=int(parse_number(item.get('snatches')) or 0),
                    published_at=str(item.get('time') or group.get('groupTime') or ''),
                    discount='FREE' if is_free else ('NEUTRAL' if item.get('isNeutralLeech') else 'NORMAL'),
                    is_free=is_free,
                    details_url=urljoin(self.base_url, f"torrents.php?id={group.get('groupId', '')}&torrentid={tid}"),
                    download_token=f'gazelle:{tid}',
                ))
                if len(results) >= limit:
                    return results
        return results

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        tid = download_token.split(':', 1)[-1]
        resp = self._request('GET', '/torrents.php', params={'action': 'download', 'id': tid}, extra_headers=self._auth_headers())
        return {'mode': 'bytes', 'filename': f'{self.site_id}-{tid}.torrent', 'content': resp.content}


class NexusPHPAdapter(BaseSiteAdapter):
    adapter_name = 'nexusphp'

    def _cookie_headers(self) -> dict[str, str]:
        cookie = self.credential.get('cookie', '').strip()
        if not cookie:
            raise SiteAdapterError('请先填写站点浏览器 Cookie')
        return {'Cookie': cookie, 'Accept': 'text/html,application/xhtml+xml,*/*'}

    def sync_account(self) -> AccountSnapshot:
        index_html = self._request('GET', '/index.php', extra_headers=self._cookie_headers()).text
        uid_match = re.search(r'userdetails\.php\?id=(\d+)', index_html)
        if not uid_match:
            raise SiteAdapterError('未能从首页识别用户 ID，请检查 Cookie 是否有效')
        uid = uid_match.group(1)

        user_html = self._request('GET', '/userdetails.php', params={'id': uid}, extra_headers=self._cookie_headers()).text
        parser = _TableDOMParser()
        parser.feed(user_html)

        username = ''
        for href, text in parser.links:
            if f'userdetails.php?id={uid}' in href and text:
                username = text
                break

        uploaded = downloaded = None
        ratio = bonus = None
        user_class = ''
        seeding = leeching = seeding_size = None

        for row in parser.rows:
            if len(row) < 2:
                continue
            head, val = row[0]['text'], row[1]['text']
            if any(k in head for k in ('传输', '傳送', 'Transfers')):
                m_up = re.search(r'(?:上[传傳]量|Uploaded)\s*[:：]?\s*([\d.,]+\s*[KMGTPE]?i?B)', val, re.I)
                m_dl = re.search(r'(?:下[载載]量|Downloaded)\s*[:：]?\s*([\d.,]+\s*[KMGTPE]?i?B)', val, re.I)
                m_rt = re.search(r'(?:分享率|Ratio)\s*[:：]?\s*([\d.,]+|Inf\.|∞)', val, re.I)
                if m_up:
                    uploaded = parse_size_bytes(m_up.group(1))
                if m_dl:
                    downloaded = parse_size_bytes(m_dl.group(1))
                if m_rt:
                    ratio = parse_number(m_rt.group(1))
            elif any(k in head for k in ('等级', '等級', 'Class')):
                img_title = next((t for _, _, t in row[1]['imgs'] if t), '')
                user_class = img_title or val
            elif any(k in head for k in ('魔力', 'Karma', '魅力', '星焱')):
                bonus = parse_number(val)
            elif any(k in head for k in ('当前做种', '當前做種', 'Active Torrents', '做种')):
                nums = re.findall(r'\d+', val)
                if nums:
                    seeding = int(nums[0])
                if len(nums) >= 2:
                    leeching = int(nums[1])
                m_sz = re.search(r'([\d.,]+\s*[KMGTPE]?i?B)', val, re.I)
                if m_sz:
                    seeding_size = parse_size_bytes(m_sz.group(1))

        if uploaded is None:
            m_up = re.search(r'(?:上[传傳]量|Uploaded)\s*[:：]?\s*([\d.,]+\s*[KMGTPE]?i?B)', index_html, re.I)
            if m_up:
                uploaded = parse_size_bytes(m_up.group(1))
        if downloaded is None:
            m_dl = re.search(r'(?:下[载載]量|Downloaded)\s*[:：]?\s*([\d.,]+\s*[KMGTPE]?i?B)', index_html, re.I)
            if m_dl:
                downloaded = parse_size_bytes(m_dl.group(1))
        if bonus is None:
            m_bn = re.search(r'(?:魔力值?|Karma)\s*[:：]?\s*([\d,]+(?:\.\d+)?)', index_html, re.I)
            if m_bn:
                bonus = parse_number(m_bn.group(1))

        bonus_per_hour = None
        try:
            bonus_html = self._request('GET', '/mybonus.php', extra_headers=self._cookie_headers()).text
            m_bph = re.search(r'(?:你当前每小时能获取|你當前每小時能獲取|You are currently getting)\D*([\d.,]+)', bonus_html)
            if m_bph:
                bonus_per_hour = parse_number(m_bph.group(1))
        except SiteAdapterError:
            pass

        msg_match = re.search(r'messages\.php[^>]*>(\d+)', index_html)
        unread_messages = int(msg_match.group(1)) if msg_match else 0

        return AccountSnapshot(
            site_id=self.site_id, adapter=self.adapter_name,
            username=username, uid=uid, user_class=user_class,
            uploaded=uploaded, downloaded=downloaded, ratio=ratio,
            bonus=bonus, bonus_per_hour=bonus_per_hour,
            seeding=seeding, seeding_size=seeding_size, leeching=leeching,
            unread_messages=unread_messages, synced_at=_now_iso(),
        )

    def checkin(self) -> CheckinResult:
        path = self.credential.get('attendance_path', '').strip() or '/attendance.php'
        if not path.startswith('/'):
            path = '/' + path
        html = self._request('GET', path, extra_headers=self._cookie_headers()).text
        if re.search(r'captcha|验证码|驗證碼|g-recaptcha|h-captcha|cf-turnstile', html, re.I):
            return CheckinResult(
                site_id=self.site_id, adapter=self.adapter_name, status='challenge',
                message='该站点签到需要图形或人机验证码，请打开网页手动签到', checked_at=_now_iso(),
            )
        if re.search(r'已经签到|已签到|今天已经签过到|Already signed|already attended', html, re.I):
            return CheckinResult(
                site_id=self.site_id, adapter=self.adapter_name, status='already_checked_in',
                message='今日已完成签到', checked_at=_now_iso(),
            )
        m_gain = re.search(r'(?:签到成功|簽到成功|获得|獲得|got)\D{0,16}([\d.]+)\s*(?:点|點|个|個)?\s*(?:魔力|Karma|积分|積分)?', html, re.I)
        if m_gain or re.search(r'签到成功|簽到成功|连续签到|連續簽到', html, re.I):
            delta = parse_number(m_gain.group(1)) if m_gain else None
            msg = f'签到成功，获得 {delta:g} 魔力' if delta is not None else '签到成功'
            return CheckinResult(
                site_id=self.site_id, adapter=self.adapter_name, status='checked_in',
                message=msg, bonus_delta=delta, checked_at=_now_iso(),
            )
        return CheckinResult(
            site_id=self.site_id, adapter=self.adapter_name, status='unsupported',
            message='未检测到标准签到回执，该站可能未启用 /attendance.php 签到', checked_at=_now_iso(),
        )

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        params: dict[str, Any] = {'search': query, 'incldead': 1}
        if free_only:
            params['spstate'] = 2
        html = self._request('GET', '/torrents.php', params=params, extra_headers=self._cookie_headers()).text
        parser = _TableDOMParser()
        parser.feed(html)

        results: list[SearchTorrent] = []
        for row in parser.rows:
            detail_link = dl_link = None
            discount = 'NORMAL'
            size_val = 0
            numbers: list[int] = []

            for cell in row:
                for href, text, title in cell['links']:
                    if 'details.php?id=' in href and not detail_link:
                        detail_link = (href, title or text)
                    elif 'download.php?id=' in href and not dl_link:
                        dl_link = href
                for cls, alt, title in cell['imgs']:
                    sig = f'{cls} {alt} {title}'.lower()
                    if 'free2up' in sig or '2xfree' in sig or '2x free' in sig:
                        discount = '2XFREE'
                    elif 'free' in sig:
                        discount = 'FREE'
                    elif '50pct' in sig or '50%' in sig:
                        discount = '50%'
                    elif '30pct' in sig or '30%' in sig:
                        discount = '30%'
                    elif '2up' in sig or '2x' in sig:
                        discount = '2X'
                txt = cell['text']
                if not size_val and re.search(r'[\d.]+\s*[KMGTPE]i?B', txt, re.I):
                    size_val = parse_size_bytes(txt)
                elif re.fullmatch(r'[\d,]+', txt):
                    numbers.append(int(txt.replace(',', '')))

            if not detail_link:
                continue
            href, title = detail_link
            tid = (parse_qs(urlsplit(href).query).get('id') or [''])[0]
            if not tid:
                continue
            is_free = discount in ('FREE', '2XFREE')
            if free_only and not is_free:
                continue
            seeders = numbers[-3] if len(numbers) >= 3 else (numbers[0] if numbers else 0)
            leechers = numbers[-2] if len(numbers) >= 3 else 0
            snatched = numbers[-1] if len(numbers) >= 3 else 0
            results.append(SearchTorrent(
                site_id=self.site_id, site_name=self.site_name, torrent_id=tid, title=title,
                size=size_val, seeders=seeders, leechers=leechers, snatched=snatched,
                discount=discount, is_free=is_free,
                details_url=urljoin(self.base_url, href),
                download_token=f'nexusphp:{dl_link or f"download.php?id={tid}"}',
            ))
            if len(results) >= limit:
                break
        return results

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        rel = download_token.split(':', 1)[-1]
        resp = self._request('GET', rel, extra_headers=self._cookie_headers())
        tid = (parse_qs(urlsplit(rel).query).get('id') or ['torrent'])[0]
        return {'mode': 'bytes', 'filename': f'{self.site_id}-{tid}.torrent', 'content': resp.content}


class TorznabAdapter(BaseSiteAdapter):
    adapter_name = 'torznab'

    def sync_account(self) -> AccountSnapshot:
        raise SiteAdapterError('Torznab 索引器仅支持聚合搜索，不支持账号数据同步')

    def search(self, query: str, *, free_only: bool = False, limit: int = 40) -> list[SearchTorrent]:
        apikey = self.credential.get('api_key', '').strip()
        if not apikey:
            raise SiteAdapterError('请先填写 Torznab API Key')
        resp = self._request('GET', '/api', params={'t': 'search', 'q': query, 'apikey': apikey})
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise SiteAdapterError('Torznab 返回 XML 格式无效') from exc
        if root.tag.lower().endswith('error'):
            raise SiteAdapterError(f"Torznab 错误（{root.attrib.get('code', '')}）：{root.attrib.get('description', '请求失败')}")

        results: list[SearchTorrent] = []
        for item in root.findall('.//item')[:limit]:
            title = (item.findtext('title') or '').strip()
            link = (item.findtext('link') or '').strip()
            guid = (item.findtext('guid') or link).strip()
            if not title or not link:
                continue
            attrs = {
                el.attrib['name'].lower(): el.attrib.get('value', '')
                for el in item if el.tag.endswith('attr') and el.attrib.get('name')
            }
            is_free = parse_number(attrs.get('downloadvolumefactor')) == 0.0
            if free_only and not is_free:
                continue
            results.append(SearchTorrent(
                site_id=self.site_id, site_name=self.site_name, torrent_id=guid, title=title,
                size=parse_size_bytes(attrs.get('size') or item.findtext('size')),
                seeders=int(parse_number(attrs.get('seeders')) or 0),
                leechers=int(parse_number(attrs.get('peers')) or 0),
                snatched=int(parse_number(attrs.get('grabs')) or 0),
                published_at=(item.findtext('pubDate') or '').strip(),
                discount='FREE' if is_free else 'NORMAL', is_free=is_free,
                details_url=(item.findtext('comments') or '').strip(),
                download_token=f'torznab:{link}',
            ))
        return results

    def fetch_download_payload(self, download_token: str) -> dict[str, Any]:
        target = download_token.split(':', 1)[-1]
        if target.startswith('magnet:'):
            return {'mode': 'url', 'url': target}
        resp = self._request('GET', target, send_credentials=False)
        return {'mode': 'bytes', 'filename': f'{self.site_id}.torrent', 'content': resp.content}


ADAPTER_CLASSES: dict[str, type[BaseSiteAdapter]] = {
    'mteam': MTeamAdapter,
    'rousipro': RousiProAdapter,
    'unit3d_api': Unit3DApiAdapter,
    'gazelle_api': GazelleApiAdapter,
    'nexusphp': NexusPHPAdapter,
    'torznab': TorznabAdapter,
}


def build_site_adapter(
    site_id: str,
    *,
    site_name: str = '',
    homepage: str = '',
    credential: dict[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> BaseSiteAdapter:
    cred = credential or {}
    meta = BY_ID.get(site_id, {})
    resolved_name = site_name or meta.get('name') or site_id
    base_url = resolve_site_base_url(site_id, homepage)
    mode = infer_adapter_mode(site_id, base_url, cred.get('auth_mode', 'auto'))
    cls = ADAPTER_CLASSES.get(mode, NexusPHPAdapter)
    return cls(site_id, resolved_name, base_url, cred, transport=transport)
