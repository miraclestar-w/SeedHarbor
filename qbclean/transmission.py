"""Transmission RPC adapter. Only explicit task removal mutates the daemon.

Protocol references: Transmission docs/rpc-spec.md (4.0.6 and main).
Both legacy RPC and JSON-RPC 2.0 are supported; announce URLs stay in memory.
"""
import hashlib
import re
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

from .qbit import tracker_host, redact_message
from .torrent_reader import TorrentReader


def snake(value):
    return re.sub(r'(?<!^)(?=[A-Z])', '_', value).lower().replace('-', '_')


def normalized(value):
    if isinstance(value, dict):
        return {snake(k): normalized(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalized(v) for v in value]
    return value


def rpc_url(url):
    parts = urlsplit(url)
    path = parts.path.rstrip('/')
    if path in ('', '/transmission', '/transmission/web'):
        path = '/transmission/rpc'
    elif path.endswith('/web'):
        path = path[:-4] + '/rpc'
    return urlunsplit((parts.scheme, parts.netloc, path, '', ''))


class TransmissionClient(TorrentReader):
    fields = ['hashString', 'name', 'downloadDir', 'totalSize', 'sizeWhenDone', 'percentDone',
              'metadataPercentComplete', 'status', 'error', 'errorString', 'uploadedEver',
              'downloadedEver', 'uploadRatio', 'rateUpload', 'rateDownload', 'addedDate',
              'doneDate', 'activityDate', 'secondsSeeding', 'labels', 'trackers', 'editDate',
              'dateCreated']

    def __init__(self, connection):
        self.connection = connection
        self.url = rpc_url(connection.transmission_url)
        self.client = httpx.Client(timeout=httpx.Timeout(120, connect=10), trust_env=False,
                                  follow_redirects=False,
                                  auth=(connection.transmission_username, connection.transmission_password)
                                  if connection.transmission_username else None,
                                  limits=httpx.Limits(max_connections=4, max_keepalive_connections=4))
        self.session = None
        self.session_id = ''
        self.modern = False
        self.session_lock = threading.Lock()

    def close(self):
        self.client.close()

    def rpc(self, method, arguments=None):
        # Retry only the server's explicit CSRF rejection; never retry ambiguous writes.
        for attempt in range(3):
            args = arguments or {}
            if self.modern:
                args = {snake(k): [snake(v) for v in values] if k == 'fields' else values
                        for k, values in args.items()}
                payload = {'jsonrpc': '2.0', 'method': snake(method), 'params': args, 'id': 1}
            else:
                payload = {'method': method, 'arguments': args, 'tag': 1}
            response = self.client.post(self.url, json=payload, headers={'X-Transmission-Session-Id': self.session_id})
            if response.status_code == 409:
                sid = response.headers.get('X-Transmission-Session-Id', '')
                if not sid:
                    raise RuntimeError('Transmission 未返回有效会话标识')
                self.session_id = sid
                version = response.headers.get('X-Transmission-Rpc-Version', '')
                if version.split('.')[0].isdigit() and int(version.split('.')[0]) >= 6:
                    self.modern = True
                continue
            if response.status_code in (401, 403):
                raise RuntimeError('Transmission 认证或访问限制未通过，请检查账号、密码及 RPC 白名单')
            if response.status_code != 200:
                raise RuntimeError(f'Transmission RPC 返回 HTTP {response.status_code}')
            try:
                body = response.json()
            except ValueError:
                raise RuntimeError('Transmission 返回内容不是 RPC 数据，请填写 RPC 地址') from None
            if not isinstance(body, dict):
                raise RuntimeError('Transmission RPC 响应格式错误')
            if self.modern:
                if body.get('jsonrpc') != '2.0' or body.get('id') != 1 or 'error' in body or not isinstance(body.get('result'), dict):
                    raise RuntimeError('Transmission RPC 操作未成功，未继续处理')
                result = body['result']
            else:
                if body.get('result') != 'success' or not isinstance(body.get('arguments', {}), dict):
                    raise RuntimeError('Transmission RPC 操作未成功，未继续处理')
                result = body.get('arguments', {})
            return normalized(result)
        raise RuntimeError('Transmission 会话更新失败，请稍后重试')

    def login(self):
        with self.session_lock:
            if self.session is None:
                candidates = [self.connection.transmission_url, *(getattr(self.connection, 'transmission_fallback_urls', None) or ())]
                candidates = [rpc_url(u) for u in candidates if isinstance(u, str) and u.strip()]
                last_err = None
                session = None
                for idx, candidate in enumerate(candidates or [self.url]):
                    if idx > 0:
                        self.url = candidate
                        self.session_id = ''
                    try:
                        session = self.rpc('session-get')
                        break
                    except (httpx.ConnectError, httpx.TimeoutException) as exc:
                        last_err = exc
                        continue
                if session is None:
                    if last_err is not None:
                        raise last_err
                    session = self.rpc('session-get')
                if not isinstance(session.get('version'), str) or not session['version'].strip():
                    raise RuntimeError('Transmission 未返回有效版本信息')
                if session.get('rpc_version', 0) < 16:
                    raise RuntimeError('需要 Transmission 3.00 或更新版本')
                self.session = session
        return 'Transmission ' + self.session['version']

    def speed_limits(self):
        s = self.rpc('session-get')
        return {
            'alt_enabled': bool(s.get('alt_speed_enabled')),
            'dl_limit_kib': int(s.get('speed_limit_down') or 0) if s.get('speed_limit_down_enabled') else 0,
            'up_limit_kib': int(s.get('speed_limit_up') or 0) if s.get('speed_limit_up_enabled') else 0,
        }

    def set_speed_limits(self, *, toggle_alt=False, alt_enabled=None, dl_limit_kib=None, up_limit_kib=None):
        args = {}
        if toggle_alt:
            cur = self.speed_limits()
            args['alt-speed-enabled'] = not cur['alt_enabled']
        elif alt_enabled is not None:
            args['alt-speed-enabled'] = bool(alt_enabled)
        if dl_limit_kib is not None:
            val = int(dl_limit_kib)
            args['speed-limit-down-enabled'] = val > 0
            if val > 0:
                args['speed-limit-down'] = val
        if up_limit_kib is not None:
            val = int(up_limit_kib)
            args['speed-limit-up-enabled'] = val > 0
            if val > 0:
                args['speed-limit-up'] = val
        if args:
            self.rpc('session-set', args)
        return self.speed_limits()

    _READONLY_SESSION_KEYS = {
        'blocklist_size', 'config_dir', 'rpc_version', 'rpc_version_minimum',
        'rpc_version_semver', 'session_id', 'units', 'version',
    }

    _CAMEL_SESSION_KEYS = {
        'seed_ratio_limit': 'seedRatioLimit',
        'seed_ratio_limited': 'seedRatioLimited',
    }

    def get_preferences(self):
        s = self.rpc('session-get')
        return {
            'client_id': 'transmission',
            'name': 'Transmission',
            'listen_port': int(s.get('peer_port') or 0),
            'upnp': bool(s.get('port_forwarding_enabled')),
            'save_path': str(s.get('download_dir') or ''),
            'alt_enabled': bool(s.get('alt_speed_enabled')),
            'dl_limit_kib': int(s.get('speed_limit_down') or 0) if s.get('speed_limit_down_enabled') else 0,
            'up_limit_kib': int(s.get('speed_limit_up') or 0) if s.get('speed_limit_up_enabled') else 0,
            'alt_dl_kib': int(s.get('alt_speed_down') or 0),
            'alt_up_kib': int(s.get('alt_speed_up') or 0),
            'max_connec': int(s.get('peer_limit_global') or 0),
            'max_connec_per_torrent': int(s.get('peer_limit_per_torrent') or 0),
            'max_active_downloads': int(s.get('download_queue_size') or 0),
            'max_active_uploads': int(s.get('seed_queue_size') or 0),
            'dht': bool(s.get('dht_enabled')),
            'pex': bool(s.get('pex_enabled')),
            'network_interface': '',
            'raw': dict(s),
        }

    def set_preferences(self, req):
        args = {}
        if isinstance(getattr(req, 'values', None), dict) and req.values:
            for k, v in req.values.items():
                ks = str(k or '').strip()
                if not ks or ks in self._READONLY_SESSION_KEYS:
                    continue
                if ks == 'dl_limit_kib':
                    iv = max(0, int(v or 0))
                    args['speed-limit-down-enabled'] = iv > 0
                    if iv > 0:
                        args['speed-limit-down'] = iv
                elif ks == 'up_limit_kib':
                    iv = max(0, int(v or 0))
                    args['speed-limit-up-enabled'] = iv > 0
                    if iv > 0:
                        args['speed-limit-up'] = iv
                elif ks in self._CAMEL_SESSION_KEYS:
                    args[self._CAMEL_SESSION_KEYS[ks]] = v
                else:
                    args[ks.replace('_', '-')] = v
        if req.listen_port is not None:
            args['peer-port'] = int(req.listen_port)
        if req.upnp is not None:
            args['port-forwarding-enabled'] = bool(req.upnp)
        if req.save_path is not None and req.save_path.strip():
            args['download-dir'] = req.save_path.strip()
        if req.alt_enabled is not None:
            args['alt-speed-enabled'] = bool(req.alt_enabled)
        if req.dl_limit_kib is not None:
            v = int(req.dl_limit_kib)
            args['speed-limit-down-enabled'] = v > 0
            if v > 0:
                args['speed-limit-down'] = v
        if req.up_limit_kib is not None:
            v = int(req.up_limit_kib)
            args['speed-limit-up-enabled'] = v > 0
            if v > 0:
                args['speed-limit-up'] = v
        if req.alt_dl_kib is not None:
            args['alt-speed-down'] = int(req.alt_dl_kib)
        if req.alt_up_kib is not None:
            args['alt-speed-up'] = int(req.alt_up_kib)
        if req.max_connec is not None:
            args['peer-limit-global'] = int(req.max_connec)
        if req.max_connec_per_torrent is not None:
            args['peer-limit-per-torrent'] = int(req.max_connec_per_torrent)
        if req.max_active_downloads is not None:
            args['download-queue-size'] = int(req.max_active_downloads)
        if req.max_active_uploads is not None:
            args['seed-queue-size'] = int(req.max_active_uploads)
        if req.dht is not None:
            args['dht-enabled'] = bool(req.dht)
        if req.pex is not None:
            args['pex-enabled'] = bool(req.pex)
        if args:
            self.rpc('session-set', args)
        return self.get_preferences()

    @staticmethod
    def raw_hash(ident):
        if not isinstance(ident, str) or not re.fullmatch(r'tr:(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})', ident):
            raise ValueError('无效的 Transmission 任务标识')
        return ident[3:].lower()

    def torrent_rows(self, fields, hashes=None):
        self.login()
        args = {'fields': fields}
        if hashes is not None:
            if not hashes:
                raise ValueError('不允许用空任务列表读取或修改全部 Transmission 任务')
            args['ids'] = [self.raw_hash(h) for h in hashes]
        rows = self.rpc('torrent-get', args).get('torrents')
        if not isinstance(rows, list) or any(not isinstance(t, dict) for t in rows):
            raise RuntimeError('Transmission 未返回有效任务列表')
        return rows

    def task(self, row):
        raw = str(row.get('hash_string', '')).lower()
        self.raw_hash('tr:' + raw)
        save_path = row.get('download_dir', '')
        from .paths import normalize
        try:
            normalize(save_path)
        except ValueError:
            raise RuntimeError('Transmission 未返回绝对保存路径，无法核对文件')
        progress = row.get('percent_done', 0)
        status = row.get('status')
        state = {0: 'pausedUP' if progress >= 1 else 'pausedDL', 1: 'checkingQueued', 2: 'checking',
                 3: 'queuedDL', 4: 'downloading', 5: 'queuedUP', 6: 'uploading'}.get(status, 'checkingUnknown')
        if row.get('metadata_percent_complete', 0) < 1:
            state = 'metaDL'
        error = str(row.get('error_string', ''))
        if row.get('error') == 3:
            state = 'missingFiles' if any(s in error.lower() for s in ('no data found', 'no such file', "couldn't find", 'missing', '找不到', '不存在')) else 'checkingError'
        return {'hash': 'tr:' + raw, 'infohash_v1' if len(raw) == 40 else 'infohash_v2': raw, 'client_id': 'transmission',
                'downloader': 'Transmission', 'name': row.get('name', raw), 'save_path': save_path,
                # The display name need not equal the actual torrent root directory.
                'content_path': '', 'download_path': self.session.get('incomplete_dir', '') if self.session.get('incomplete_dir_enabled') else '',
                'progress': progress, 'state': state, 'size': row.get('size_when_done', 0),
                'total_size': row.get('total_size', 0), 'uploaded': row.get('uploaded_ever', 0),
                'downloaded': row.get('downloaded_ever', 0),
                'ratio': 1e12 if row.get('upload_ratio') == -2 else row.get('upload_ratio', -1),
                'upspeed': row.get('rate_upload', 0), 'dlspeed': row.get('rate_download', 0),
                'added_on': row.get('added_date', 0), 'completion_on': row.get('done_date', 0),
                'creation_date': row.get('date_created', 0),
                'last_activity': row.get('activity_date', 0), 'seeding_time': row.get('seconds_seeding'),
                'tags': row.get('labels', []), 'category': '', 'edit_date': row.get('edit_date', 0),
                'tracker_host': next((tracker_host(t.get('announce', '')) for t in row.get('trackers', []) if tracker_host(t.get('announce', ''))), '')}

    def infos(self):
        return [self.task(t) for t in self.torrent_rows(self.fields)]

    def overview(self):
        version = self.login()
        rows = self.torrent_rows(self.fields)
        tasks = [self.task(t) for t in rows]
        if len({t['hash'] for t in tasks}) != len(tasks):
            raise RuntimeError('Transmission 返回重复任务，已停止读取')
        addresses = {}
        for task, row in zip(tasks, rows):
            for tracker in row.get('trackers', []):
                url = tracker.get('announce', '')
                host = tracker_host(url)
                if host:
                    ident = hashlib.sha256(url.encode()).hexdigest()
                    entry = addresses.setdefault(ident, {'id': ident, 'host': host, 'hashes': []})
                    if task['hash'] not in entry['hashes']:
                        entry['hashes'].append(task['hash'])
        from .paths import normalize
        protected = []
        if self.session.get('config_dir'):
            try:
                protected = [normalize(self.session['config_dir'], fold=False)]
            except ValueError:
                raise RuntimeError('Transmission 配置目录格式无法识别，无法确认保护范围') from None
        return {'captured_at': time.time(), 'version': version, 'torrents': tasks,
                'qb_metadata': {'tags': sorted({tag for t in tasks for tag in t['tags']}), 'categories': {}, 'synced_at': time.time()},
                'trackers': list(addresses.values()), 'files': {}, 'details': {}, 'detail_errors': {},
                'files_complete': False, 'disk': None, 'demo': False,
                'protected_paths': protected,
                'downloaders': [{'id': 'transmission', 'name': 'Transmission', 'version': version, 'tasks': len(tasks)}]}

    def one(self, ident, fields):
        rows = self.torrent_rows(['hashString', *fields], [ident])
        if len(rows) != 1 or rows[0].get('hash_string', '').lower() != self.raw_hash(ident):
            raise RuntimeError('Transmission 任务已变化或消失，请重新同步')
        return rows[0]

    def files(self, ident):
        row = self.one(ident, ['files', 'fileStats'])
        files, stats = row.get('files'), row.get('file_stats')
        if not isinstance(files, list) or not isinstance(stats, list) or len(files) != len(stats):
            raise RuntimeError('Transmission 文件清单不完整')
        return [{'index': i, 'name': f['name'], 'size': f['length'],
                 'progress': min(1, f.get('bytes_completed', 0) / f['length']) if f['length'] else 1,
                 'priority': 1 if stats[i].get('wanted') else 0}
                for i, f in enumerate(files)]

    def trackers(self, ident):
        row = self.one(ident, ['trackerStats'])
        if not isinstance(row.get('tracker_stats'), list):
            raise RuntimeError('Transmission tracker 状态不完整')
        result = []
        for tracker in row['tracker_stats']:
            host = tracker_host(tracker.get('announce', ''))
            if not host:
                continue
            attempted = tracker.get('has_announced', bool(tracker.get('last_announce_time', 0)))
            status = 4 if attempted and (not tracker.get('last_announce_succeeded', False) or tracker.get('last_announce_timed_out')) else 2 if attempted else 1
            result.append({'host': host, 'status': status, 'message': redact_message(tracker.get('last_announce_result', '')),
                           'seeds': tracker.get('seeder_count'), 'peers': tracker.get('leecher_count')})
        return result

    def peers(self, ident):
        row = self.one(ident, ['peers'])
        raw = row.get('peers') or []
        if not isinstance(raw, list):
            return []
        result = []
        for p in raw:
            if not isinstance(p, dict):
                continue
            result.append({
                'address': str(p.get('address') or ''),
                'port': int(p.get('port') or 0),
                'client': str(p.get('client_name') or p.get('clientName') or ''),
                'progress': round(float(p.get('progress') or 0.0), 4),
                'dl_speed': int(p.get('rate_to_client') or p.get('rateToClient') or 0),
                'up_speed': int(p.get('rate_to_peer') or p.get('rateToPeer') or 0),
                'flags': str(p.get('flag_str') or p.get('flagStr') or ''),
                'country': '',
            })
        return result

    def delete_tasks(self, hashes):
        if not hashes:
            raise ValueError('未指定 Transmission 任务，拒绝移除全部任务')
        raw = [self.raw_hash(h) for h in hashes]
        self.login()
        self.rpc('torrent-remove', {'ids': raw, 'delete-local-data': False})

    def verify_torrents(self, hashes):
        if not hashes:
            return
        self.login()
        self.rpc('torrent-verify', {'ids': [self.raw_hash(h) for h in hashes]})

    def start_torrents(self, hashes):
        if not hashes:
            return
        self.login()
        self.rpc('torrent-start', {'ids': [self.raw_hash(h) for h in hashes]})

    def stop_torrents(self, hashes):
        if not hashes:
            return
        self.login()
        self.rpc('torrent-stop', {'ids': [self.raw_hash(h) for h in hashes]})

    def reannounce_torrents(self, hashes):
        if not hashes:
            return
        self.login()
        self.rpc('torrent-reannounce', {'ids': [self.raw_hash(h) for h in hashes]})

    def torrent_verify_states(self, hashes):
        if not hashes:
            return {}
        rows = self.torrent_rows(
            ['hashString', 'status', 'percentDone', 'recheckProgress', 'error', 'errorString', 'name', 'downloadDir'],
            hashes,
        )
        return {str(row.get('hash_string', '')).lower(): row for row in rows if row.get('hash_string')}

    def add_torrents(self, *, urls=(), files=(), save_path='', tags=(), paused=False):
        self.login()
        clean_tags = [t.strip() for t in tags if t.strip()]
        added = 0
        for url in urls:
            args = {'filename': url, 'paused': bool(paused)}
            if save_path:
                args['download-dir'] = save_path
            if clean_tags:
                args['labels'] = clean_tags
            self.rpc('torrent-add', args)
            added += 1
        for _, b64 in files:
            args = {'metainfo': b64, 'paused': bool(paused)}
            if save_path:
                args['download-dir'] = save_path
            if clean_tags:
                args['labels'] = clean_tags
            self.rpc('torrent-add', args)
            added += 1
        return {'added': added}

    def update_labels(self, hashes, *, action, tags=(), old_tag='', new_tag=''):
        rows = self.torrent_rows(['hashString', 'labels'], hashes)
        clean_tags = [t.strip() for t in tags if t.strip()]
        updated = 0
        for row in rows:
            raw = str(row.get('hash_string', '')).lower()
            current = [str(x).strip() for x in (row.get('labels') or []) if str(x).strip()]
            if action == 'add':
                next_labels = list(dict.fromkeys([*current, *clean_tags]))
            elif action == 'remove':
                drop = set(clean_tags)
                next_labels = [x for x in current if x not in drop]
            elif action == 'replace':
                old_t, new_t = old_tag.strip(), new_tag.strip()
                if not old_t or not new_t:
                    raise ValueError('请填写要替换的原标签和新标签')
                next_labels = list(dict.fromkeys([new_t if x == old_t else x for x in current]))
            elif action == 'set':
                next_labels = list(dict.fromkeys(clean_tags))
            else:
                continue
            if next_labels != current:
                self.rpc('torrent-set', {'ids': [raw], 'labels': next_labels})
                updated += 1
        return {'updated': updated}

    def replace_tracker(self, hashes, find, replace):
        if not find or find == replace:
            raise ValueError('请填写不同的查找内容与替换内容')
        rows = self.torrent_rows(['hashString', 'trackers'], hashes)
        updated_tasks, updated_trackers = 0, 0
        for row in rows:
            raw = str(row.get('hash_string', '')).lower()
            pairs = []
            for tr in row.get('trackers') or []:
                orig = str(tr.get('announce', ''))
                if find in orig and tr.get('id') is not None:
                    new_url = orig.replace(find, replace)
                    if new_url != orig:
                        pairs.extend([tr['id'], new_url])
            if pairs:
                self.rpc('torrent-set', {'ids': [raw], 'trackerReplace': pairs})
                updated_tasks += 1
                updated_trackers += len(pairs) // 2
        return {'updated_tasks': updated_tasks, 'updated_trackers': updated_trackers}

    def add_trackers(self, hashes, urls):
        self.login()
        clean = [u.strip() for u in urls if u.strip()]
        if not clean:
            raise ValueError('请填写至少一个 Tracker 地址')
        self.rpc('torrent-set', {'ids': [self.raw_hash(h) for h in hashes], 'trackerAdd': clean})
        return {'updated_tasks': len(hashes), 'updated_trackers': len(hashes) * len(clean)}

    def set_location(self, hashes, location, *, move=True, groups=None):
        self.login()
        if not hashes:
            raise ValueError('未指定 Transmission 任务')
        target = location.strip()
        if not target:
            raise ValueError('请填写目标目录')
        if not move or not groups:
            self.rpc('torrent-set-location', {'ids': [self.raw_hash(h) for h in hashes], 'location': target, 'move': bool(move)})
            return {'moved': len(hashes)}
        # For shared-file groups, move the physical data with the first task, then
        # repoint sibling cross-seed tasks without colliding moves.
        handled = set()
        for group in groups:
            members = [h for h in group if h in set(hashes) and h not in handled]
            if not members:
                continue
            self.rpc('torrent-set-location', {'ids': [self.raw_hash(members[0])], 'location': target, 'move': True})
            if len(members) > 1:
                self.rpc('torrent-set-location', {'ids': [self.raw_hash(h) for h in members[1:]], 'location': target, 'move': False})
            handled.update(members)
        remaining = [h for h in hashes if h not in handled]
        if remaining:
            self.rpc('torrent-set-location', {'ids': [self.raw_hash(h) for h in remaining], 'location': target, 'move': True})
        return {'moved': len(hashes)}
