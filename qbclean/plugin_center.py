"""MoviePilot-style plugin center and lightweight 5-field cron scheduler for PT automation."""
from __future__ import annotations

from datetime import datetime, timezone
import random
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from . import credentials, log_buffer
from .site_adapters import SiteAdapterError

BUILTIN_PLUGINS: list[dict[str, Any]] = [
    {
        'id': 'site-auto-checkin',
        'name': '站点自动签到',
        'version': '1.0.0',
        'author': 'SeedHarbor',
        'category': '站点自动化',
        'icon': 'check-circle',
        'description': '按 Cron 定时自动执行全部已接入站点的每日签到，支持随机延迟防并发与 Bark 汇总通知。',
        'default_cron': '0 8 * * *',
        'default_config': {
            'site_ids': '',
            'jitter_sec': 15,
            'notify_bark': True,
        },
        'config_schema': [
            {'key': 'site_ids', 'label': '指定站点 ID（留空则签到全部已接入站点，逗号分隔）', 'type': 'text', 'placeholder': '留空表示全部'},
            {'key': 'jitter_sec', 'label': '随机延迟上限（秒，0-120）', 'type': 'number', 'min': 0, 'max': 120},
            {'key': 'notify_bark', 'label': '完成后推送 Bark 通知摘要', 'type': 'boolean'},
        ],
    },
    {
        'id': 'site-account-sync',
        'name': '站点数据定时同步',
        'version': '1.0.0',
        'author': 'SeedHarbor',
        'category': '数据管理',
        'icon': 'refresh-cw',
        'description': '定时刷新所有已接入站点的上传/下载、分享率、魔力值、时魔与做种数快照。',
        'default_cron': '0 */6 * * *',
        'default_config': {
            'site_ids': '',
            'notify_bark': False,
        },
        'config_schema': [
            {'key': 'site_ids', 'label': '指定站点 ID（留空则同步全部，逗号分隔）', 'type': 'text', 'placeholder': '留空表示全部'},
            {'key': 'notify_bark', 'label': '同步完成推送 Bark 通知', 'type': 'boolean'},
        ],
    },
    {
        'id': 'free-torrent-watch',
        'name': '免费种子监控推送',
        'version': '1.0.0',
        'author': 'SeedHarbor',
        'category': '订阅推送',
        'icon': 'radio',
        'description': '按关键词/IMDb 定时跨站检索免费种子，自动去重并一键推送到 qBittorrent 或 Transmission。',
        'default_cron': '*/30 * * * *',
        'default_config': {
            'keywords': '',
            'site_ids': '',
            'free_only': True,
            'min_seeders': 1,
            'max_size_gib': 0,
            'downloader': 'qb',
            'save_path': '',
            'category': '',
            'tags': 'AutoFree',
            'paused': False,
            'notify_bark': True,
        },
        'config_schema': [
            {'key': 'keywords', 'label': '监控关键词（逗号分隔，支持片名或 IMDb tt 编号）', 'type': 'text', 'placeholder': '例如：2160p, Remux, tt1234567'},
            {'key': 'site_ids', 'label': '限定站点 ID（留空则搜索全部已接入站点）', 'type': 'text', 'placeholder': '留空表示全部'},
            {'key': 'free_only', 'label': '仅推送 Free / 2xFree 优惠种子', 'type': 'boolean'},
            {'key': 'min_seeders', 'label': '最少做种人数', 'type': 'number', 'min': 0, 'max': 1000},
            {'key': 'max_size_gib', 'label': '最大单种体积（GiB，0 为不限）', 'type': 'number', 'min': 0, 'max': 10000},
            {'key': 'downloader', 'label': '目标下载器', 'type': 'select', 'options': [['qb', 'qBittorrent'], ['transmission', 'Transmission']]},
            {'key': 'save_path', 'label': '保存路径（留空用下载器默认路径）', 'type': 'text', 'placeholder': '/vol1/1000/PT'},
            {'key': 'category', 'label': '分类（仅 qBittorrent）', 'type': 'text', 'placeholder': '可选'},
            {'key': 'tags', 'label': '自动附加标签（逗号分隔）', 'type': 'text', 'placeholder': 'AutoFree'},
            {'key': 'paused', 'label': '推送后默认暂停', 'type': 'boolean'},
            {'key': 'notify_bark', 'label': '推送新种子时发送 Bark 通知', 'type': 'boolean'},
        ],
    },
    {
        'id': 'red-torrent-watchdog',
        'name': '红种/异常巡检告警',
        'version': '1.0.0',
        'author': 'SeedHarbor',
        'category': '下载器运维',
        'icon': 'activity',
        'description': '定时巡检 qBittorrent / Transmission 中的 Tracker 异常与断种任务，超阈值自动 Bark 告警。',
        'default_cron': '0 21 * * *',
        'default_config': {
            'min_error_count': 1,
            'notify_bark': True,
        },
        'config_schema': [
            {'key': 'min_error_count', 'label': '触发告警的最少异常任务数', 'type': 'number', 'min': 1, 'max': 5000},
            {'key': 'notify_bark', 'label': '发现异常时推送 Bark 告警', 'type': 'boolean'},
        ],
    },
]

BUILTIN_BY_ID = {p['id']: p for p in BUILTIN_PLUGINS}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _parse_cron_field(expr: str, lo: int, hi: int) -> set[int]:
    values: set[int] = set()
    for part in expr.split(','):
        part = part.strip()
        if not part:
            raise ValueError('Cron 字段为空')
        step = 1
        if '/' in part:
            base, step_s = part.split('/', 1)
            step = int(step_s)
            if step <= 0:
                raise ValueError('Cron 步长必须大于 0')
        else:
            base = part
        if base == '*':
            start, end = lo, hi
        elif '-' in base:
            a, b = base.split('-', 1)
            start, end = int(a), int(b)
        else:
            start = end = int(base)
        if start < lo or end > hi or start > end:
            raise ValueError(f'Cron 数值超出范围 ({lo}-{hi})')
        values.update(range(start, end + 1, step))
    return values


def validate_cron(expr: str) -> str:
    cleaned = ' '.join(str(expr or '').strip().split())
    parts = cleaned.split(' ')
    if len(parts) != 5:
        raise ValueError('Cron 表达式需为标准 5 段格式（分 时 日 月 周），例如：0 8 * * *')
    _parse_cron_field(parts[0], 0, 59)
    _parse_cron_field(parts[1], 0, 23)
    _parse_cron_field(parts[2], 1, 31)
    _parse_cron_field(parts[3], 1, 12)
    _parse_cron_field(parts[4], 0, 7)
    return cleaned


def cron_matches(expr: str, dt: datetime) -> bool:
    parts = expr.split(' ')
    if len(parts) != 5:
        return False
    try:
        mins = _parse_cron_field(parts[0], 0, 59)
        hours = _parse_cron_field(parts[1], 0, 23)
        days = _parse_cron_field(parts[2], 1, 31)
        months = _parse_cron_field(parts[3], 1, 12)
        dows = _parse_cron_field(parts[4], 0, 7)
        if 7 in dows:
            dows.add(0)
        # Python weekday(): Mon=0..Sun=6 -> Cron: Sun=0, Mon=1..Sat=6
        cron_dow = (dt.weekday() + 1) % 7
        return (
            dt.minute in mins
            and dt.hour in hours
            and dt.day in days
            and dt.month in months
            and cron_dow in dows
        )
    except ValueError:
        return False


def _default_store() -> dict[str, Any]:
    return {
        'installed': {
            'site-auto-checkin': {
                'enabled': False,
                'cron': '0 8 * * *',
                'config': dict(BUILTIN_BY_ID['site-auto-checkin']['default_config']),
                'last_run_at': '',
                'last_status': '',
                'last_message': '',
                'history': [],
            },
            'site-account-sync': {
                'enabled': False,
                'cron': '0 */6 * * *',
                'config': dict(BUILTIN_BY_ID['site-account-sync']['default_config']),
                'last_run_at': '',
                'last_status': '',
                'last_message': '',
                'history': [],
            },
        },
        'custom_plugins': [],
        'state': {},
    }


class PluginCenter:
    """Manages plugin installation, configuration, execution, and cron scheduling."""

    def __init__(
        self,
        *,
        current_state: Callable[[], Any],
        data_dir: Callable[[], Any],
        read_json: Callable[[str, Any], Any],
        save_json: Callable[[str, Any], None],
        run_checkin: Callable[[list[str]], dict[str, Any]],
        run_sync: Callable[[list[str]], dict[str, Any]],
        run_search: Callable[[str, list[str], bool, int], dict[str, Any]],
        run_push: Callable[[dict[str, Any]], dict[str, Any]],
        client_hub_getter: Callable[[], Any] | None = None,
        notify_bark: Callable[[str, str], None] | None = None,
    ) -> None:
        self._current_state = current_state
        self._data_dir = data_dir
        self._read_json = read_json
        self._save_json = save_json
        self._run_checkin = run_checkin
        self._run_sync = run_sync
        self._run_search = run_search
        self._run_push = run_push
        self._client_hub_getter = client_hub_getter
        self._notify_bark = notify_bark

        self._lock = threading.RLock()
        self._running_ids: set[str] = set()
        self._last_tick_minute: dict[str, str] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._store: dict[str, Any] = self._load_store()

    def _load_store(self) -> dict[str, Any]:
        raw = self._read_json('plugins.json', None)
        if not isinstance(raw, dict):
            return _default_store()
        store = _default_store()
        if isinstance(raw.get('installed'), dict):
            store['installed'] = raw['installed']
        if isinstance(raw.get('custom_plugins'), list):
            store['custom_plugins'] = [p for p in raw['custom_plugins'] if isinstance(p, dict) and p.get('id')]
        if isinstance(raw.get('state'), dict):
            store['state'] = raw['state']
        return store

    def _persist(self) -> None:
        self._save_json('plugins.json', self._store)

    def start_scheduler(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, name='seedharbor-plugins', daemon=True)
            self._thread.start()

    def stop_scheduler(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.wait(25.0):
            try:
                now = datetime.now()
                minute_key = now.strftime('%Y-%m-%d %H:%M')
                due: list[str] = []
                with self._lock:
                    for pid, inst in self._store.get('installed', {}).items():
                        if not inst.get('enabled'):
                            continue
                        cron = str(inst.get('cron') or '').strip()
                        if not cron or self._last_tick_minute.get(pid) == minute_key:
                            continue
                        if cron_matches(cron, now):
                            self._last_tick_minute[pid] = minute_key
                            due.append(pid)
                for pid in due:
                    threading.Thread(
                        target=self._safe_run_scheduled,
                        args=(pid,),
                        name=f'plugin-{pid}',
                        daemon=True,
                    ).start()
            except Exception:
                pass

    def _safe_run_scheduled(self, plugin_id: str) -> None:
        try:
            self.run_plugin(plugin_id, manual=False)
        except Exception as exc:
            log_buffer.record_event('WARNING', 'plugins', f'Scheduled run failed for {plugin_id}: {exc}')

    def _all_specs(self) -> dict[str, dict[str, Any]]:
        specs = {p['id']: dict(p) for p in BUILTIN_PLUGINS}
        for cp in self._store.get('custom_plugins', []):
            pid = str(cp.get('id') or '').strip()
            if pid and pid not in specs:
                specs[pid] = dict(cp)
        return specs

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            specs = self._all_specs()
            installed_map = self._store.get('installed', {})
            catalog = []
            installed = []
            for pid, spec in specs.items():
                is_inst = pid in installed_map
                catalog.append({**spec, 'installed': is_inst, 'builtin': pid in BUILTIN_BY_ID})
                if is_inst:
                    rec = installed_map[pid]
                    installed.append({
                        **spec,
                        'builtin': pid in BUILTIN_BY_ID,
                        'enabled': bool(rec.get('enabled', False)),
                        'cron': str(rec.get('cron') or spec.get('default_cron') or ''),
                        'config': dict(rec.get('config') or spec.get('default_config') or {}),
                        'last_run_at': str(rec.get('last_run_at') or ''),
                        'last_status': str(rec.get('last_status') or ''),
                        'last_message': str(rec.get('last_message') or ''),
                        'history': list(rec.get('history') or [])[-10:],
                        'running': pid in self._running_ids,
                    })
            return {
                'installed': installed,
                'catalog': catalog,
                'scheduler_running': bool(self._thread and self._thread.is_alive()),
            }

    def install(self, plugin_id: str) -> dict[str, Any]:
        with self._lock:
            specs = self._all_specs()
            spec = specs.get(plugin_id)
            if not spec:
                raise ValueError(f'未找到插件：{plugin_id}')
            if plugin_id not in self._store['installed']:
                self._store['installed'][plugin_id] = {
                    'enabled': False,
                    'cron': str(spec.get('default_cron') or '0 8 * * *'),
                    'config': dict(spec.get('default_config') or {}),
                    'last_run_at': '',
                    'last_status': '',
                    'last_message': '',
                    'history': [],
                }
                self._persist()
        log_buffer.record_event('INFO', 'plugins', f'Installed plugin {plugin_id}')
        return self.snapshot()

    def uninstall(self, plugin_id: str) -> dict[str, Any]:
        with self._lock:
            self._store['installed'].pop(plugin_id, None)
            self._persist()
        log_buffer.record_event('INFO', 'plugins', f'Uninstalled plugin {plugin_id}')
        return self.snapshot()

    def configure(self, plugin_id: str, *, enabled: bool, cron: str, config: dict[str, Any]) -> dict[str, Any]:
        clean_cron = validate_cron(cron) if cron.strip() else ''
        with self._lock:
            specs = self._all_specs()
            if plugin_id not in specs:
                raise ValueError(f'未找到插件：{plugin_id}')
            inst = self._store['installed'].setdefault(plugin_id, {
                'enabled': False,
                'cron': str(specs[plugin_id].get('default_cron') or ''),
                'config': dict(specs[plugin_id].get('default_config') or {}),
                'last_run_at': '',
                'last_status': '',
                'last_message': '',
                'history': [],
            })
            inst['enabled'] = bool(enabled)
            inst['cron'] = clean_cron
            merged_cfg = dict(inst.get('config') or {})
            for k, v in (config or {}).items():
                if isinstance(k, str) and len(k) <= 64:
                    merged_cfg[k] = v
            inst['config'] = merged_cfg
            self._persist()
        log_buffer.record_event('INFO', 'plugins', f'Configured plugin {plugin_id} (enabled={enabled}, cron={clean_cron})')
        return self.snapshot()

    def import_custom_manifest(self, payload: dict[str, Any]) -> dict[str, Any]:
        items = payload.get('plugins') if isinstance(payload.get('plugins'), list) else [payload]
        added = 0
        with self._lock:
            existing = {p['id']: idx for idx, p in enumerate(self._store['custom_plugins'])}
            for raw in items[:30]:
                if not isinstance(raw, dict):
                    continue
                pid = str(raw.get('id') or '').strip().lower()
                name = str(raw.get('name') or '').strip()
                if not pid or not name or pid in BUILTIN_BY_ID:
                    continue
                webhook = str(raw.get('webhook_url') or '').strip()
                if webhook:
                    parsed = urlsplit(webhook)
                    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
                        raise ValueError(f'自定义插件 {name} 的 webhook_url 格式无效')
                spec = {
                    'id': pid[:64],
                    'name': name[:80],
                    'version': str(raw.get('version') or '1.0.0')[:24],
                    'author': str(raw.get('author') or 'Custom')[:48],
                    'category': str(raw.get('category') or '自定义插件')[:32],
                    'icon': str(raw.get('icon') or 'terminal')[:32],
                    'description': str(raw.get('description') or '自定义 Webhook / 定时任务插件')[:240],
                    'default_cron': validate_cron(str(raw.get('default_cron') or raw.get('cron') or '0 9 * * *')),
                    'action_type': 'webhook',
                    'default_config': {
                        'webhook_url': webhook,
                        'method': str(raw.get('method') or 'POST').upper() if str(raw.get('method') or 'POST').upper() in ('GET', 'POST') else 'POST',
                        'notify_bark': bool(raw.get('notify_bark', False)),
                    },
                    'config_schema': [
                        {'key': 'webhook_url', 'label': 'Webhook / 触发地址 (HTTP/HTTPS)', 'type': 'text', 'placeholder': 'https://...'},
                        {'key': 'method', 'label': '请求方法', 'type': 'select', 'options': [['POST', 'POST'], ['GET', 'GET']]},
                        {'key': 'notify_bark', 'label': '执行完成后发送 Bark 通知', 'type': 'boolean'},
                    ],
                }
                if pid in existing:
                    self._store['custom_plugins'][existing[pid]] = spec
                else:
                    self._store['custom_plugins'].append(spec)
                    existing[pid] = len(self._store['custom_plugins']) - 1
                added += 1
            if not added:
                raise ValueError('未解析到有效的自定义插件定义（需包含 id 与 name，且不能与内置插件重名）')
            self._persist()
        return {'added': added, **self.snapshot()}

    def _record_run(self, plugin_id: str, status: str, message: str) -> dict[str, Any]:
        ts = _now_iso()
        entry = {'at': ts, 'status': status, 'message': message[:400]}
        with self._lock:
            inst = self._store['installed'].get(plugin_id)
            if inst is not None:
                inst['last_run_at'] = ts
                inst['last_status'] = status
                inst['last_message'] = entry['message']
                hist = list(inst.get('history') or [])
                hist.append(entry)
                inst['history'] = hist[-20:]
                self._persist()
        return entry

    def run_plugin(self, plugin_id: str, *, manual: bool = True) -> dict[str, Any]:
        with self._lock:
            if plugin_id in self._running_ids:
                raise ValueError('该插件正在运行中，请稍候')
            inst = self._store['installed'].get(plugin_id)
            if not inst:
                raise ValueError('请先安装该插件后再运行')
            cfg = dict(inst.get('config') or {})
            spec = self._all_specs().get(plugin_id, {})
            self._running_ids.add(plugin_id)

        try:
            if not manual:
                jitter = int(cfg.get('jitter_sec') or 0)
                if 0 < jitter <= 120:
                    time.sleep(random.uniform(0, jitter))

            status = 'ok'
            message = ''

            if plugin_id == 'site-auto-checkin':
                ids = [s.strip() for s in str(cfg.get('site_ids') or '').split(',') if s.strip()]
                res = self._run_checkin(ids)
                results = res.get('results') or {}
                ok_n = sum(1 for r in results.values() if r.get('status') in ('checked_in', 'already_checked_in'))
                err_n = sum(1 for r in results.values() if r.get('status') in ('error', 'challenge'))
                skip_n = len(results) - ok_n - err_n
                message = f'已签到 {ok_n} 站，跳过/不支持 {skip_n} 站，异常 {err_n} 站'
                if err_n and not ok_n:
                    status = 'warn'
                if cfg.get('notify_bark') and self._notify_bark:
                    self._notify_bark('SeedHarbor 自动签到', message)

            elif plugin_id == 'site-account-sync':
                ids = [s.strip() for s in str(cfg.get('site_ids') or '').split(',') if s.strip()]
                res = self._run_sync(ids)
                message = f"同步完成：成功 {res.get('synced', 0)} / {res.get('total', 0)} 站"
                if cfg.get('notify_bark') and self._notify_bark:
                    self._notify_bark('SeedHarbor 站点同步', message)

            elif plugin_id == 'free-torrent-watch':
                kws = [k.strip() for k in str(cfg.get('keywords') or '').split(',') if k.strip()]
                if not kws:
                    raise ValueError('请先在插件配置中填写监控关键词')
                ids = [s.strip() for s in str(cfg.get('site_ids') or '').split(',') if s.strip()]
                free_only = bool(cfg.get('free_only', True))
                min_seeders = max(0, int(cfg.get('min_seeders') or 0))
                max_bytes = max(0, int(float(cfg.get('max_size_gib') or 0) * (1024 ** 3)))
                tags = [t.strip() for t in str(cfg.get('tags') or '').split(',') if t.strip()]
                with self._lock:
                    seen = set(self._store.setdefault('state', {}).get('free_watch_seen', []))
                pushed_count = 0
                matched_count = 0
                for kw in kws[:10]:
                    sres = self._run_search(kw, ids, free_only, 20)
                    for item in sres.get('items') or []:
                        tok = f"{item.get('site_id')}:{item.get('torrent_id')}"
                        if tok in seen:
                            continue
                        if int(item.get('seeders') or 0) < min_seeders:
                            continue
                        if max_bytes and int(item.get('size') or 0) > max_bytes:
                            continue
                        matched_count += 1
                        self._run_push({
                            'site_id': item['site_id'],
                            'download_token': item['download_token'],
                            'downloader': str(cfg.get('downloader') or 'qb'),
                            'save_path': str(cfg.get('save_path') or ''),
                            'category': str(cfg.get('category') or ''),
                            'tags': tags or [item.get('site_name', 'AutoFree')],
                            'paused': bool(cfg.get('paused', False)),
                        })
                        seen.add(tok)
                        pushed_count += 1
                with self._lock:
                    self._store.setdefault('state', {})['free_watch_seen'] = list(seen)[-500:]
                    self._persist()
                message = f'检索 {len(kws)} 个关键词，命中 {matched_count} 条，推送 {pushed_count} 个新种子'
                if pushed_count and cfg.get('notify_bark') and self._notify_bark:
                    self._notify_bark('SeedHarbor 免费监控推送', message)

            elif plugin_id == 'red-torrent-watchdog':
                hub = self._client_hub_getter() if self._client_hub_getter else None
                state = self._current_state()
                if hub is None:
                    raise ValueError('下载器同步模块未初始化')
                res = hub.query(state.connection, client_id='all', status='error', page=1, limit=20)
                err_total = int((res.get('summary') or {}).get('filtered') or 0)
                threshold = max(1, int(cfg.get('min_error_count') or 1))
                message = f'当前异常/红种任务共 {err_total} 个（告警阈值 {threshold}）'
                if err_total >= threshold:
                    status = 'warn'
                    if cfg.get('notify_bark') and self._notify_bark:
                        self._notify_bark('SeedHarbor 红种巡检告警', message)

            elif spec.get('action_type') == 'webhook':
                url = str(cfg.get('webhook_url') or '').strip()
                if not url:
                    raise ValueError('请先配置自定义插件的 Webhook 地址')
                method = str(cfg.get('method') or 'POST').upper()
                with httpx.Client(timeout=20.0) as client:
                    resp = client.request(method, url, json={'plugin_id': plugin_id, 'source': 'seedharbor'} if method == 'POST' else None)
                message = f'Webhook 已触发（HTTP {resp.status_code}）'
                if resp.status_code >= 400:
                    status = 'warn'
                if cfg.get('notify_bark') and self._notify_bark:
                    self._notify_bark(f"SeedHarbor · {spec.get('name', plugin_id)}", message)
            else:
                raise ValueError(f'未知插件类型：{plugin_id}')

            entry = self._record_run(plugin_id, status, message)
            log_buffer.record_event('INFO', 'plugins', f'Plugin {plugin_id} finished: {message}')
            return {'ok': True, 'run': entry, **self.snapshot()}
        except (ValueError, SiteAdapterError) as exc:
            entry = self._record_run(plugin_id, 'error', str(exc))
            raise ValueError(str(exc)) from None
        except Exception as exc:
            msg = f'执行异常：{type(exc).__name__}: {exc}'
            self._record_run(plugin_id, 'error', msg)
            raise ValueError(msg) from None
        finally:
            with self._lock:
                self._running_ids.discard(plugin_id)
