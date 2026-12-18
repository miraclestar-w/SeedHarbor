"""In-memory hot cache, incremental delta sync, and server-side query engine for qB & TR."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
import tempfile
import threading
import time

from .qbit import tracker_host
from .runtime import data_directory

DEAD_PATTERNS = (
    'not registered', 'unregistered', 'torrent not exists', 'torrent does not exist',
    'not exist', 'deleted', 'banned', '已被删除', '种子不存在',
)

TR_STATE_NAMES = {
    0: 'paused', 1: 'checkWait', 2: 'checking', 3: 'dlWait',
    4: 'downloading', 5: 'seedWait', 6: 'seeding',
}

TR_LIVE_FIELDS = [
    'id', 'hashString', 'name', 'totalSize', 'percentDone', 'status',
    'rateUpload', 'rateDownload', 'uploadedEver', 'downloadedEver', 'uploadRatio',
    'addedDate', 'doneDate', 'activityDate', 'eta', 'secondsSeeding',
    'peersSendingToUs', 'peersGettingFromUs', 'trackerStats',
    'downloadDir', 'labels', 'error', 'errorString', 'trackers',
]

SORT_FIELDS = {
    'name', 'downloader', 'size', 'progress', 'bucket',
    'seeders', 'leechers', 'dlspeed', 'upspeed', 'ratio',
    'uploaded', 'downloaded', 'eta', 'seeding_time',
    'completed_on', 'last_activity', 'tracker', 'category', 'save_path', 'added_on',
}


def classify_error_kind(err_code: int, err_str: str) -> str:
    if err_code == 3:
        return 'local'
    low = str(err_str or '').lower()
    if low and any(p in low for p in DEAD_PATTERNS):
        return 'dead'
    if err_code == 2:
        return 'tracker_err'
    if err_code == 1:
        return 'tracker_warn'
    return ''


def qb_bucket(st: str) -> str:
    s = str(st or '')
    if s in ('error', 'missingFiles'):
        return 'error'
    if s in ('checkingUP', 'checkingDL', 'checkingResumeData', 'moving', 'allocating'):
        return 'checking'
    if s in ('pausedUP', 'pausedDL', 'stoppedUP', 'stoppedDL'):
        return 'paused'
    if s in ('downloading', 'stalledDL', 'metaDL', 'queuedDL', 'forcedDL'):
        return 'downloading'
    return 'seeding'


def tr_bucket(status: int, err: int, pct: float) -> str:
    if err == 3:
        return 'error'
    if status in (1, 2):
        return 'checking'
    if status == 0:
        return 'paused'
    if status in (3, 4) or pct < 0.9999:
        return 'downloading'
    return 'seeding'


def _normalize_qb_row(h: str, t: dict) -> dict:
    sz = int(t.get('size') or t.get('total_size') or 0)
    raw_tags = str(t.get('tags') or '')
    tags = [x.strip() for x in raw_tags.split(',') if x.strip()]
    st = str(t.get('state') or '')
    bkt = qb_bucket(st)
    return {
        'hash': h,
        'raw_hash': h,
        'client_id': 'qb',
        'downloader': 'qB',
        'name': str(t.get('name') or h),
        'size': sz,
        'progress': round(float(t.get('progress') or 0.0), 4),
        'state': st,
        'bucket': bkt,
        'upspeed': int(t.get('upspeed') or 0),
        'dlspeed': int(t.get('dlspeed') or 0),
        'uploaded': int(t.get('uploaded') or 0),
        'downloaded': int(t.get('downloaded') or 0),
        'ratio': round(float(t.get('ratio') or 0.0), 2),
        'seeders': int(t.get('num_seeds') or 0),
        'seeders_total': int(t.get('num_complete') or 0),
        'leechers': int(t.get('num_leechs') or 0),
        'leechers_total': int(t.get('num_incomplete') or 0),
        'eta': int(t.get('eta') or -1),
        'seeding_time': int(t.get('seeding_time') or 0),
        'completed_on': int(t.get('completion_on') or 0),
        'last_activity': int(t.get('last_activity') or 0),
        'added_on': int(t.get('added_on') or 0),
        'save_path': str(t.get('save_path') or ''),
        'category': str(t.get('category') or ''),
        'tags': tags,
        'tracker': tracker_host(str(t.get('tracker') or '')),
        'error_code': 3 if bkt == 'error' else 0,
        'error_kind': 'local' if bkt == 'error' else '',
        'error_string': st if bkt == 'error' else '',
    }


def _normalize_tr_row(r: dict) -> dict | None:
    raw_h = str(r.get('hash_string') or '').lower()
    if not raw_h:
        return None
    sz = int(r.get('total_size') or 0)
    pct = float(r.get('percent_done') or 0.0)
    st_num = int(r.get('status') or 0)
    err_code = int(r.get('error') or 0)
    bkt = tr_bucket(st_num, err_code, pct)
    trks = r.get('trackers') or []
    trk_host = tracker_host(str(trks[0].get('announce') or '')) if trks and isinstance(trks[0], dict) else ''
    err_str = str(r.get('error_string') or '')
    tstats = r.get('tracker_stats') or r.get('trackerStats') or []
    s_tot = max((int(ts.get('seederCount', ts.get('seeder_count', -1)) or -1) for ts in tstats if isinstance(ts, dict)), default=-1)
    l_tot = max((int(ts.get('leecherCount', ts.get('leecher_count', -1)) or -1) for ts in tstats if isinstance(ts, dict)), default=-1)
    return {
        'hash': 'tr:' + raw_h,
        'raw_hash': raw_h,
        'client_id': 'transmission',
        'downloader': 'TR',
        'name': str(r.get('name') or raw_h),
        'size': sz,
        'progress': round(pct, 4),
        'state': TR_STATE_NAMES.get(st_num, str(st_num)),
        'bucket': bkt,
        'upspeed': int(r.get('rate_upload') or 0),
        'dlspeed': int(r.get('rate_download') or 0),
        'uploaded': int(r.get('uploaded_ever') or 0),
        'downloaded': int(r.get('downloaded_ever') or 0),
        'ratio': round(max(0.0, float(r.get('upload_ratio') or 0.0)), 2),
        'seeders': int(r.get('peers_sending_to_us') or 0),
        'seeders_total': max(0, s_tot),
        'leechers': int(r.get('peers_getting_from_us') or 0),
        'leechers_total': max(0, l_tot),
        'eta': int(r.get('eta') if r.get('eta') is not None else -1),
        'seeding_time': int(r.get('seconds_seeding') or 0),
        'completed_on': int(r.get('done_date') or 0),
        'last_activity': int(r.get('activity_date') or 0),
        'added_on': int(r.get('added_date') or 0),
        'save_path': str(r.get('download_dir') or ''),
        'category': '',
        'tags': [str(x) for x in (r.get('labels') or []) if str(x).strip()],
        'tracker': trk_host,
        'error_code': err_code,
        'error_kind': classify_error_kind(err_code, err_str),
        'error_string': err_str,
    }


def _match_status(r: dict, key: str) -> bool:
    if key == 'seeding':
        return r['bucket'] == 'seeding'
    if key == 'downloading':
        return r['bucket'] == 'downloading'
    if key == 'paused':
        return r['bucket'] == 'paused'
    if key == 'checking':
        return r['bucket'] == 'checking'
    if key == 'active':
        return r['upspeed'] > 0 or r['dlspeed'] > 0
    if key == 'dead':
        return r.get('error_kind') == 'dead'
    if key == 'local_error':
        return r['error_code'] == 3
    if key == 'error':
        return r['error_code'] != 0
    return True


def _split_csv(value: str) -> list[str]:
    if not value:
        return []
    return [x.strip() for x in str(value).split(',') if x.strip()]


class ClientSyncHub:
    """Maintains persistent qB/TR sessions, incremental delta caches, and fast query views."""

    def __init__(self, *, qb_factory, tr_factory, poll_interval: float = 2.5, idle_ttl: float = 30.0):
        self._qb_factory = qb_factory
        self._tr_factory = tr_factory
        self._poll_interval = poll_interval
        self._idle_ttl = idle_ttl

        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None

        # Persistent sessions + config signatures
        self._qb_sig = None
        self._qb_client = None
        self._qb_rid = 0
        self._qb_raw: dict[str, dict] = {}
        self._qb_server_state: dict = {}

        self._tr_sig = None
        self._tr_client = None
        self._tr_full_at = 0.0
        self._tr_limits_at = 0.0
        self._tr_limits: dict = {'alt_enabled': False, 'dl_limit_kib': 0, 'up_limit_kib': 0}
        self._tr_id_to_hash: dict[int, str] = {}

        # Hot normalized snapshots (read under self._lock)
        self._qb_items: dict[str, dict] = {}
        self._tr_items: dict[str, dict] = {}
        self._qb_client_meta: dict | None = None
        self._tr_client_meta: dict | None = None
        self._errors: list[str] = []
        self._synced_at = 0.0

        # Background poller state
        self._last_config = None
        self._last_access = 0.0
        self._poller_started = False
        self._stop_event = threading.Event()
        self._warm_saved_at = 0.0
        self._warm_cfg_hash = ''
        self._load_warm_disk()

    def _config_hash(self, config) -> str:
        raw = repr((self._qb_signature(config), self._tr_signature(config))).encode('utf-8')
        return hashlib.sha256(raw).hexdigest()

    def _warm_cache_path(self):
        return data_directory() / 'client-hub-warm.json'

    def _load_warm_disk(self):
        try:
            p = self._warm_cache_path()
            if not p.is_file():
                return
            obj = json.loads(p.read_text(encoding='utf-8'))
            if not isinstance(obj, dict):
                return
            qb_items = obj.get('qb_items')
            tr_items = obj.get('tr_items')
            if isinstance(qb_items, dict) and isinstance(tr_items, dict):
                with self._lock:
                    self._qb_items = qb_items
                    self._tr_items = tr_items
                    self._qb_client_meta = obj.get('qb_meta')
                    self._tr_client_meta = obj.get('tr_meta')
                    self._synced_at = float(obj.get('synced_at') or time.time())
                    self._warm_cfg_hash = str(obj.get('cfg_hash') or '')
        except Exception:
            pass

    def _save_warm_disk(self, cfg_hash: str = ''):
        now = time.monotonic()
        if (now - self._warm_saved_at) < 30.0:
            return
        self._warm_saved_at = now
        tmp_name = ''
        try:
            with self._lock:
                payload = {
                    'synced_at': self._synced_at,
                    'cfg_hash': cfg_hash or self._warm_cfg_hash,
                    'qb_meta': self._qb_client_meta,
                    'tr_meta': self._tr_client_meta,
                    'qb_items': self._qb_items,
                    'tr_items': self._tr_items,
                }
            p = self._warm_cache_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                'w', encoding='utf-8', dir=p.parent, prefix='.client-hub-warm.', suffix='.tmp', delete=False
            ) as fh:
                tmp_name = fh.name
                try:
                    os.chmod(tmp_name, 0o600)
                except OSError:
                    pass
                json.dump(payload, fh, ensure_ascii=False)
            os.replace(tmp_name, p)
            tmp_name = ''
        except Exception:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

    def _qb_signature(self, config):
        return (
            bool(config.qb_enabled),
            str(config.qb_url or ''),
            tuple(getattr(config, 'qb_fallback_urls', None) or ()),
            str(config.qb_username or ''),
            str(config.qb_password or ''),
        )

    def _tr_signature(self, config):
        return (
            bool(config.transmission_enabled),
            str(config.transmission_url or ''),
            tuple(getattr(config, 'transmission_fallback_urls', None) or ()),
            str(config.transmission_username or ''),
            str(config.transmission_password or ''),
        )

    def _close_qb(self):
        if self._qb_client is not None:
            try:
                self._qb_client.close()
            except Exception:
                pass
            self._qb_client = None
        self._qb_rid = 0
        self._qb_raw.clear()
        self._qb_server_state.clear()

    def _close_tr(self):
        if self._tr_client is not None:
            try:
                self._tr_client.close()
            except Exception:
                pass
            self._tr_client = None
        self._tr_full_at = 0.0
        self._tr_limits_at = 0.0
        self._tr_id_to_hash.clear()

    def _sync_qb(self, config, force_full: bool = False):
        sig = self._qb_signature(config)
        if not config.qb_enabled or not config.qb_url:
            self._close_qb()
            self._qb_sig = sig
            return {}, None, None

        if sig != self._qb_sig:
            self._close_qb()
            self._qb_sig = sig

        for attempt in range(2):
            try:
                if self._qb_client is None:
                    self._qb_client = self._qb_factory()(config)
                    self._qb_client.login()
                    self._qb_rid = 0
                rid = 0 if force_full else self._qb_rid
                payload = self._qb_client.get('sync/maindata', {'rid': rid}).json()
                if not isinstance(payload, dict):
                    raise RuntimeError('qBittorrent sync/maindata 响应格式错误')
                self._qb_rid = int(payload.get('rid') or 0)
                srv_delta = payload.get('server_state') or {}
                if payload.get('full_update') or rid == 0:
                    self._qb_server_state = dict(srv_delta)
                    raw_map = payload.get('torrents') or {}
                    self._qb_raw = {str(k).lower(): dict(v) for k, v in raw_map.items() if isinstance(v, dict)}
                    items = {h: _normalize_qb_row(h, v) for h, v in self._qb_raw.items()}
                else:
                    self._qb_server_state.update(srv_delta)
                    with self._lock:
                        items = dict(self._qb_items)
                    for rem in (payload.get('torrents_removed') or ()):
                        rh = str(rem).lower()
                        self._qb_raw.pop(rh, None)
                        items.pop(rh, None)
                    for raw_h, delta in (payload.get('torrents') or {}).items():
                        if not isinstance(delta, dict):
                            continue
                        h = str(raw_h).lower()
                        cur = self._qb_raw.get(h)
                        if cur is None:
                            self._qb_raw[h] = dict(delta)
                        else:
                            cur.update(delta)
                        items[h] = _normalize_qb_row(h, self._qb_raw[h])

                c_up = sum(x['upspeed'] for x in items.values())
                c_dl = sum(x['dlspeed'] for x in items.values())
                lim = {
                    'alt_enabled': bool(self._qb_server_state.get('use_alt_speed_limits')),
                    'dl_limit_kib': int(self._qb_server_state.get('dl_rate_limit') or 0) // 1024,
                    'up_limit_kib': int(self._qb_server_state.get('up_rate_limit') or 0) // 1024,
                }
                qb_label = (getattr(config, 'qb_name', '') or '').strip() or 'qBittorrent'
                meta = {
                    'id': 'qb', 'name': qb_label, 'kind': 'qb', 'online': True,
                    'count': len(items), 'upspeed': c_up, 'dlspeed': c_dl,
                    'alt_speed': lim['alt_enabled'], 'limits': lim,
                }
                return items, meta, None
            except Exception as exc:
                self._close_qb()
                if attempt == 0:
                    continue
                meta = {
                    'id': 'qb', 'name': 'qBittorrent', 'kind': 'qb', 'online': False,
                    'count': 0, 'upspeed': 0, 'dlspeed': 0, 'alt_speed': False, 'error': str(exc),
                }
                return {}, meta, f'qBittorrent：{exc}'

    def _sync_tr(self, config, force_full: bool = False):
        sig = self._tr_signature(config)
        if not config.transmission_enabled or not config.transmission_url:
            self._close_tr()
            self._tr_sig = sig
            return {}, None, None

        if sig != self._tr_sig:
            self._close_tr()
            self._tr_sig = sig

        now = time.monotonic()
        for attempt in range(2):
            try:
                if self._tr_client is None:
                    self._tr_client = self._tr_factory()(config)
                    self._tr_client.login()
                    self._tr_full_at = 0.0
                    self._tr_limits_at = 0.0

                use_delta = (not force_full) and self._tr_full_at > 0 and (now - self._tr_full_at) < 120.0
                if use_delta:
                    res = self._tr_client.rpc('torrent-get', {'fields': TR_LIVE_FIELDS, 'ids': 'recently-active'})
                    with self._lock:
                        items = dict(self._tr_items)
                    for rem_id in (res.get('removed') or ()):
                        if isinstance(rem_id, int):
                            rh = self._tr_id_to_hash.pop(rem_id, None)
                            if rh:
                                items.pop(rh, None)
                    for r in (res.get('torrents') or ()):
                        if not isinstance(r, dict):
                            continue
                        norm = _normalize_tr_row(r)
                        if norm:
                            items[norm['hash']] = norm
                            tid = r.get('id')
                            if isinstance(tid, int):
                                self._tr_id_to_hash[tid] = norm['hash']
                else:
                    res = self._tr_client.rpc('torrent-get', {'fields': TR_LIVE_FIELDS})
                    items = {}
                    self._tr_id_to_hash.clear()
                    for r in (res.get('torrents') or ()):
                        if not isinstance(r, dict):
                            continue
                        norm = _normalize_tr_row(r)
                        if norm:
                            items[norm['hash']] = norm
                            tid = r.get('id')
                            if isinstance(tid, int):
                                self._tr_id_to_hash[tid] = norm['hash']
                    self._tr_full_at = now

                if force_full or (now - self._tr_limits_at) >= 15.0:
                    try:
                        self._tr_limits = self._tr_client.speed_limits()
                    except Exception:
                        pass
                    self._tr_limits_at = now

                c_up = sum(x['upspeed'] for x in items.values())
                c_dl = sum(x['dlspeed'] for x in items.values())
                tr_label = (getattr(config, 'transmission_name', '') or '').strip() or 'Transmission'
                meta = {
                    'id': 'transmission', 'name': tr_label, 'kind': 'transmission', 'online': True,
                    'count': len(items), 'upspeed': c_up, 'dlspeed': c_dl,
                    'alt_speed': self._tr_limits.get('alt_enabled', False), 'limits': dict(self._tr_limits),
                }
                return items, meta, None
            except Exception as exc:
                self._close_tr()
                if attempt == 0:
                    continue
                meta = {
                    'id': 'transmission', 'name': 'Transmission', 'kind': 'transmission', 'online': False,
                    'count': 0, 'upspeed': 0, 'dlspeed': 0, 'alt_speed': False, 'error': str(exc),
                }
                return {}, meta, f'Transmission：{exc}'

    def _get_pool(self) -> ThreadPoolExecutor:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='client-hub')
        return self._pool

    def sync_now(self, config, *, force_full: bool = False):
        with self._sync_lock:
            pool = self._get_pool()
            f_qb = pool.submit(self._sync_qb, config, force_full)
            f_tr = pool.submit(self._sync_tr, config, force_full)
            qb_items, qb_meta, qb_err = f_qb.result()
            tr_items, tr_meta, tr_err = f_tr.result()
            errors = [e for e in (qb_err, tr_err) if e]
            with self._lock:
                self._qb_items = qb_items
                self._tr_items = tr_items
                self._qb_client_meta = qb_meta
                self._tr_client_meta = tr_meta
                self._errors = errors
                self._synced_at = time.time()
                self._warm_cfg_hash = self._config_hash(config)
            self._save_warm_disk(self._warm_cfg_hash)

    def invalidate(self, config=None):
        """Force next sync to refresh limits and run immediately if config is given."""
        self._tr_limits_at = 0.0
        if config is not None:
            try:
                self.sync_now(config, force_full=False)
            except Exception:
                pass

    def _ensure_poller(self):
        if self._poller_started:
            return
        with self._lock:
            if self._poller_started:
                return
            self._stop_event.clear()
            self._poller_started = True
            t = threading.Thread(target=self._poll_loop, name='client-hub-poller', daemon=True)
            t.start()

    def close(self):
        """Stop background poller, close persistent downloader sessions, and release worker pool."""
        self._stop_event.set()
        with self._lock:
            self._poller_started = False
        with self._sync_lock:
            self._close_qb()
            self._close_tr()
            pool, self._pool = self._pool, None
        if pool is not None:
            try:
                pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass

    def _poll_loop(self):
        while not self._stop_event.wait(self._poll_interval):
            cfg = self._last_config
            if cfg is None:
                continue
            if (time.monotonic() - self._last_access) > self._idle_ttl:
                continue
            try:
                self.sync_now(cfg, force_full=False)
            except Exception:
                pass

    def prewarm(self, current_state_fn):
        """Kick off a non-blocking initial sync right after server boot so first page open is instant."""
        def _bg():
            try:
                st = current_state_fn()
                with st.lock:
                    cfg = st.connection.model_copy(deep=True)
                if (cfg.qb_enabled and cfg.qb_url) or (cfg.transmission_enabled and cfg.transmission_url):
                    self._last_config = cfg
                    self._last_access = time.monotonic()
                    self._ensure_poller()
                    self.sync_now(cfg, force_full=False)
            except Exception:
                pass
        threading.Thread(target=_bg, name='client-hub-prewarm', daemon=True).start()

    def ensure_fresh(self, config, *, force: bool = False):
        self._last_config = config
        self._last_access = time.monotonic()
        self._ensure_poller()
        cur_qb_sig = self._qb_signature(config)
        cur_tr_sig = self._tr_signature(config)
        if not force and self._synced_at > 0.0 and self._qb_sig is None and self._tr_sig is None:
            if self._warm_cfg_hash and self._warm_cfg_hash == self._config_hash(config):
                self._qb_sig = cur_qb_sig
                self._tr_sig = cur_tr_sig
                return
        sig_changed = (cur_qb_sig != self._qb_sig or cur_tr_sig != self._tr_sig)
        if force or sig_changed or self._synced_at == 0.0:
            self.sync_now(config, force_full=force)

    def siblings(self, target_hash: str) -> list[dict]:
        with self._lock:
            target = self._qb_items.get(target_hash) or self._tr_items.get(target_hash)
            if not target:
                return []
            t_name = target['name']
            t_size = target['size']
            out = []
            for pool in (self._qb_items, self._tr_items):
                for item in pool.values():
                    if item['hash'] != target_hash and item['name'] == t_name and item['size'] == t_size:
                        out.append(item)
            return out

    def query(
        self,
        config,
        *,
        client_id: str = 'all',
        status: str = '',
        tracker: str = '',
        tag: str = '',
        save_dir: str = '',
        q: str = '',
        sort: str = 'added_on',
        order: str = 'desc',
        page: int = 1,
        limit: int = 100,
        force: bool = False,
    ) -> dict:
        self.ensure_fresh(config, force=force)
        want = str(client_id or 'all').strip().lower()

        qb_label = (getattr(config, 'qb_name', '') or '').strip() or 'qBittorrent'
        tr_label = (getattr(config, 'transmission_name', '') or '').strip() or 'Transmission'
        with self._lock:
            clients = []
            for c in (self._qb_client_meta, self._tr_client_meta):
                if c is None:
                    continue
                item = dict(c)
                if item.get('id') == 'qb':
                    item['name'] = qb_label
                elif item.get('id') == 'transmission':
                    item['name'] = tr_label
                clients.append(item)
            errors = list(self._errors)
            synced_at = self._synced_at
            if want == 'qb':
                base_rows = list(self._qb_items.values())
            elif want == 'transmission':
                base_rows = list(self._tr_items.values())
            else:
                base_rows = list(self._qb_items.values()) + list(self._tr_items.values())

        # Single-pass facet + summary aggregation over base_rows
        st_counts = {
            'all': len(base_rows), 'seeding': 0, 'downloading': 0, 'active': 0,
            'paused': 0, 'checking': 0, 'local_error': 0, 'dead': 0, 'error': 0,
        }
        trackers: dict[str, int] = {}
        tags_map: dict[str, int] = {}
        dirs_map: dict[str, int] = {}
        untagged = 0
        total_up = 0
        total_dl = 0
        total_size = 0

        for r in base_rows:
            bkt = r['bucket']
            if bkt in st_counts and bkt != 'error':
                st_counts[bkt] += 1
            if r['upspeed'] > 0 or r['dlspeed'] > 0:
                st_counts['active'] += 1
            if r['error_code'] == 3:
                st_counts['local_error'] += 1
            if r.get('error_kind') == 'dead':
                st_counts['dead'] += 1
            if r['error_code'] != 0:
                st_counts['error'] += 1
            total_up += r['upspeed']
            total_dl += r['dlspeed']
            total_size += r['size']

            trk = r['tracker'] or '未知站点'
            trackers[trk] = trackers.get(trk, 0) + 1

            r_tags = r['tags']
            if not r_tags:
                untagged += 1
            else:
                for tg in r_tags:
                    tags_map[tg] = tags_map.get(tg, 0) + 1

            sp = r['save_path']
            if sp:
                dirs_map[sp] = dirs_map.get(sp, 0) + 1

        status_set = set(_split_csv(status))
        tracker_set = set(_split_csv(tracker))
        tag_set = set(_split_csv(tag))
        dir_set = set(_split_csv(save_dir))
        q_low = str(q or '').strip().lower()

        if status_set or tracker_set or tag_set or dir_set or q_low:
            filtered = []
            for r in base_rows:
                if status_set and not any(_match_status(r, k) for k in status_set):
                    continue
                if tracker_set and (r['tracker'] or '未知站点') not in tracker_set:
                    continue
                if tag_set:
                    r_tags = r['tags']
                    hit_untagged = '__untagged__' in tag_set and not r_tags
                    hit_tag = any(t in tag_set for t in r_tags)
                    if not hit_untagged and not hit_tag:
                        continue
                if dir_set and r['save_path'] not in dir_set:
                    continue
                if q_low:
                    hay = (
                        f"{r['name']} {r['tracker']} {r['save_path']} "
                        f"{r['category']} {' '.join(r['tags'])} {r['error_string']}"
                    ).lower()
                    if q_low not in hay:
                        continue
                filtered.append(r)
        else:
            filtered = base_rows

        filtered_total = len(filtered)
        filtered_size = sum(r['size'] for r in filtered) if filtered is not base_rows else total_size
        filtered_up = sum(r['upspeed'] for r in filtered) if filtered is not base_rows else total_up
        filtered_dl = sum(r['dlspeed'] for r in filtered) if filtered is not base_rows else total_dl

        sort_key = sort if sort in SORT_FIELDS else 'added_on'
        reverse = str(order or 'desc').lower() != 'asc'
        if sort_key in ('name', 'downloader', 'bucket', 'tracker', 'category', 'save_path'):
            filtered.sort(key=lambda r: str(r.get(sort_key) or '').lower(), reverse=reverse)
        elif sort_key == 'seeders':
            filtered.sort(
                key=lambda r: (int(r.get('seeders_total') or 0), int(r.get('seeders') or 0)),
                reverse=reverse,
            )
        elif sort_key == 'leechers':
            filtered.sort(
                key=lambda r: (int(r.get('leechers_total') or 0), int(r.get('leechers') or 0)),
                reverse=reverse,
            )
        elif sort_key == 'eta':
            def _eta_key(r: dict) -> int:
                v = int(r.get('eta') if r.get('eta') is not None else -1)
                return v if 0 <= v < 8640000 else 999999999
            filtered.sort(key=_eta_key, reverse=reverse)
        else:
            filtered.sort(key=lambda r: float(r.get(sort_key) or 0), reverse=reverse)

        if limit and limit > 0:
            safe_limit = min(int(limit), 500)
            total_pages = max(1, math.ceil(filtered_total / safe_limit))
            safe_page = max(1, min(int(page or 1), total_pages))
            start = (safe_page - 1) * safe_limit
            page_rows = filtered[start:start + safe_limit]
        else:
            safe_limit = 0
            total_pages = 1
            safe_page = 1
            page_rows = filtered

        summary = {
            'total': st_counts['all'],
            'seeding': st_counts['seeding'],
            'downloading': st_counts['downloading'],
            'paused': st_counts['paused'],
            'checking': st_counts['checking'],
            'dead': st_counts['dead'],
            'error': st_counts['error'],
            'active': st_counts['active'],
            'size': total_size,
            'upspeed': total_up,
            'dlspeed': total_dl,
        }

        facets = {
            'status': st_counts,
            'trackers': sorted(trackers.items(), key=lambda x: (-x[1], x[0])),
            'tags': sorted(tags_map.items(), key=lambda x: (-x[1], x[0])),
            'untagged': untagged,
            'dirs': sorted(dirs_map.items(), key=lambda x: (-x[1], x[0])),
        }

        return {
            'clients': clients,
            'summary': summary,
            'facets': facets,
            'torrents': page_rows,
            'page': safe_page,
            'limit': safe_limit,
            'total_pages': total_pages,
            'filtered_total': filtered_total,
            'filtered_size': filtered_size,
            'filtered_up': filtered_up,
            'filtered_dl': filtered_dl,
            'synced_at': synced_at,
            'errors': errors,
        }

    def widget_summary(self, config) -> dict:
        self.ensure_fresh(config, force=False)
        qb_label = (getattr(config, 'qb_name', '') or '').strip() or 'qBittorrent'
        tr_label = (getattr(config, 'transmission_name', '') or '').strip() or 'Transmission'
        with self._lock:
            clients = []
            for c in (self._qb_client_meta, self._tr_client_meta):
                if c is None:
                    continue
                item = dict(c)
                if item.get('id') == 'qb':
                    item['name'] = qb_label
                elif item.get('id') == 'transmission':
                    item['name'] = tr_label
                clients.append(item)
            all_rows = list(self._qb_items.values()) + list(self._tr_items.values())
        return {
            'total': len(all_rows),
            'seeding': sum(1 for x in all_rows if x['bucket'] == 'seeding'),
            'downloading': sum(1 for x in all_rows if x['bucket'] == 'downloading'),
            'dead': sum(1 for x in all_rows if x.get('error_kind') == 'dead'),
            'error': sum(1 for x in all_rows if x['error_code'] != 0),
            'upspeed': sum(x['upspeed'] for x in all_rows),
            'dlspeed': sum(x['dlspeed'] for x in all_rows),
            'clients': [
                {'id': c['id'], 'name': c['name'], 'online': c['online'],
                 'count': c['count'], 'alt_speed': c.get('alt_speed', False),
                 'upspeed': c.get('upspeed', 0), 'dlspeed': c.get('dlspeed', 0)}
                for c in clients
            ],
        }
