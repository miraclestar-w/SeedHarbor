"""Downloader torrent companion actions: add, batch tags, batch trackers, and move location."""
import base64

from fastapi import APIRouter

from ..client_hub import ClientSyncHub
from ..engine import is_root, norm, safe_state
from ..log_buffer import get_logs, record_event
from ..poster_cache import lookup_poster
from ..models import (
    AutoTagSites, BatchMoveLocation, BatchTagUpdate, BatchTrackerUpdate,
    ClientPreferencesUpdate, ClientSpeedLimitRequest, ClientTorrentActionRequest, TorrentAdd,
)
from ..qbit import tracker_host


def create_router(*, current_state, idle_required, data_view, store_snapshot,
                  qb_factory, tr_factory):
    router = APIRouter()
    hub = ClientSyncHub(qb_factory=qb_factory, tr_factory=tr_factory)
    router.client_hub = hub
    hub.prewarm(current_state)

    def resolve_targets(hashes=(), resource_ids=(), site_id=''):
        selected = set(hashes)
        if resource_ids or site_id:
            view = data_view()
            if not view:
                raise ValueError('请先读取下载器任务')
            if resource_ids:
                by_id = {g['id']: g for g in view['cross_seed']['resources']}
                for rid in resource_ids:
                    group = by_id.get(rid)
                    if not group:
                        raise ValueError('所选资源已变化，请刷新后重试')
                    selected.update(group['hashes'])
            if site_id:
                for t in view['tasks']:
                    if site_id in t.get('sites', ()):
                        selected.add(t['hash'])
        if not selected:
            raise ValueError('请先选择要操作的任务或资源')
        return sorted(selected)

    @router.post('/api/torrents/add')
    def add_torrents(req: TorrentAdd):
        state = current_state()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
        urls = [u.strip() for u in req.urls if u.strip()]
        if any(not u.startswith(('magnet:', 'http://', 'https://')) for u in urls):
            raise ValueError('链接必须以 magnet:、http:// 或 https:// 开头')
        raw_files, b64_files = [], []
        total_bytes = 0
        for item in req.files:
            try:
                decoded = base64.b64decode(item.content_base64, validate=True)
            except ValueError:
                raise ValueError(f'种子文件 {item.name} 编码无效') from None
            total_bytes += len(decoded)
            if total_bytes > 16 * 1024 * 1024:
                raise ValueError('单次上传的种子文件总大小不能超过 16 MiB')
            raw_files.append((item.name, decoded))
            b64_files.append((item.name, item.content_base64))
        if not urls and not raw_files:
            raise ValueError('请输入磁力链接 / 种子地址，或选择本地 .torrent 文件')
        if req.downloader == 'qb':
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('请先添加并配置 qBittorrent 连接')
            client = qb_factory()(config)
            try:
                result = client.add_torrents(urls=urls, files=raw_files, save_path=req.save_path.strip(),
                                             category=req.category.strip(), tags=req.tags, paused=req.paused)
            finally:
                client.close()
        else:
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('请先添加并配置 Transmission 连接')
            client = tr_factory()(config)
            try:
                result = client.add_torrents(urls=urls, files=b64_files, save_path=req.save_path.strip(),
                                             tags=req.tags, paused=req.paused)
            finally:
                client.close()
        with state.lock:
            if state.snapshot:
                store_snapshot({**state.snapshot, 'needs_refresh': True,
                                'refresh_reason': '已添加新种子，请同步下载器变化更新列表。'})
        return {'ok': True, **result}

    @router.post('/api/torrents/tags')
    def batch_update_tags(req: BatchTagUpdate):
        state = current_state()
        with state.lock:
            idle_required()
            hashes = resolve_targets(req.hashes, req.resource_ids)
            config = state.connection.model_copy(deep=True)
        qb_hashes = [h for h in hashes if not h.startswith('tr:')]
        tr_hashes = [h for h in hashes if h.startswith('tr:')]
        updated = 0
        if qb_hashes:
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('qBittorrent 未连接或未配置')
            qb = qb_factory()(config)
            try:
                updated += qb.update_tags(qb_hashes, action=req.action, tags=req.tags,
                                          old_tag=req.old_tag, new_tag=req.new_tag, category=req.category)['updated']
            finally:
                qb.close()
        if tr_hashes:
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                updated += tr.update_labels(tr_hashes, action=req.action, tags=req.tags,
                                            old_tag=req.old_tag, new_tag=req.new_tag)['updated']
            finally:
                tr.close()
        with state.lock:
            if state.snapshot:
                store_snapshot({**state.snapshot, 'needs_refresh': True,
                                'refresh_reason': '已修改任务标签或分类，正在等待同步刷新。'})
        return {'ok': True, 'tasks': len(hashes), 'updated': updated}

    @router.post('/api/torrents/trackers')
    def batch_update_trackers(req: BatchTrackerUpdate):
        state = current_state()
        with state.lock:
            idle_required()
            hashes = resolve_targets(req.hashes, req.resource_ids, req.site_id)
            config = state.connection.model_copy(deep=True)
        qb_hashes = [h for h in hashes if not h.startswith('tr:')]
        tr_hashes = [h for h in hashes if h.startswith('tr:')]
        updated_tasks, updated_trackers = 0, 0
        if qb_hashes:
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('qBittorrent 未连接或未配置')
            qb = qb_factory()(config)
            try:
                res = (qb.replace_tracker(qb_hashes, req.find, req.replace) if req.action == 'replace'
                       else qb.add_trackers(qb_hashes, req.urls))
                updated_tasks += res['updated_tasks']
                updated_trackers += res['updated_trackers']
            finally:
                qb.close()
        if tr_hashes:
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                res = (tr.replace_tracker(tr_hashes, req.find, req.replace) if req.action == 'replace'
                       else tr.add_trackers(tr_hashes, req.urls))
                updated_tasks += res['updated_tasks']
                updated_trackers += res['updated_trackers']
            finally:
                tr.close()
        with state.lock:
            if state.snapshot:
                store_snapshot({**state.snapshot, 'needs_refresh': True,
                                'refresh_reason': '已批量修改 Tracker，请同步下载器变化。'})
        return {'ok': True, 'tasks': len(hashes), 'updated_tasks': updated_tasks, 'updated_trackers': updated_trackers}

    @router.post('/api/torrents/move')
    def batch_move_location(req: BatchMoveLocation):
        target_dir = norm(req.location.strip(), fold=False)
        if is_root(target_dir):
            raise ValueError('不能将种子移动到系统根目录或磁盘根目录，请指定具体子目录')
        state = current_state()
        with state.lock:
            idle_required()
            base_hashes = set(resolve_targets(req.hashes, req.resource_ids))
            view = data_view()
            config = state.connection.model_copy(deep=True)
            final_hashes = set(base_hashes)
            shared_groups = []
            if view:
                for g in view['cross_seed']['resources']:
                    members = set(g['hashes'])
                    if members & base_hashes:
                        if req.include_shared:
                            final_hashes.update(members)
                        shared_groups.append(g['hashes'])
                task_by_hash = {t['hash']: t for t in view['tasks']}
                for h in sorted(final_hashes):
                    t = task_by_hash.get(h)
                    if t and not safe_state(t):
                        raise ValueError('所选任务（或共用同一文件的辅种任务）尚未完成或正在检查／移动，暂不能移动：' + t['name'])
        qb_hashes = sorted(h for h in final_hashes if not h.startswith('tr:'))
        tr_hashes = sorted(h for h in final_hashes if h.startswith('tr:'))
        if qb_hashes and tr_hashes and req.move_files:
            raise ValueError('所选资源同时被 qBittorrent 和 Transmission 共用；两个下载器路径可能不同，无法同时自动移动磁盘文件。请先在 NAS 侧移动文件，再分别勾选“仅修改指向目录”更新。')
        moved = 0
        if qb_hashes:
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('qBittorrent 未连接或未配置')
            qb = qb_factory()(config)
            try:
                moved += qb.set_location(qb_hashes, target_dir)['moved']
            finally:
                qb.close()
        if tr_hashes:
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                moved += tr.set_location(tr_hashes, target_dir, move=req.move_files, groups=shared_groups)['moved']
            finally:
                tr.close()
        with state.lock:
            if state.snapshot:
                store_snapshot({**state.snapshot, 'needs_refresh': True,
                                'refresh_reason': '已提交移动保存目录，请等待下载器移动完成后同步下载器变化。'})
            notifier = getattr(state, 'notifier', None)
            notifications = getattr(state, 'notifications', None)
        if notifier and notifications:
            notifier.dispatch(
                notifications, 'move',
                title='SeedHarbor 批量移动目录完成',
                body=f'已移动 {moved} 个任务至 {target_dir}',
                is_error=False,
            )
        return {'ok': True, 'tasks': len(final_hashes), 'moved': moved,
                'expanded_shared': len(final_hashes - base_hashes), 'location': target_dir}

    @router.post('/api/torrents/auto-tag-sites')
    def auto_tag_sites(req: AutoTagSites):
        state = current_state()
        with state.lock:
            idle_required()
            view = data_view()
            if not view:
                raise ValueError('请先读取下载器任务列表')
            config = state.connection.model_copy(deep=True)
            site_names = {s['id']: s['name'] for s in view['sites'] if s.get('recognized') and s.get('name')}
            qb_plan = {}
            tr_plan = {}
            by_site = {}
            for t in view['tasks']:
                existing = {x.strip().lower() for x in (t.get('qb_labels', {}).get('tags') or []) if isinstance(x, str)}
                if isinstance(t.get('tags'), str):
                    existing.update(x.strip().lower() for x in t['tags'].split(',') if x.strip())
                elif isinstance(t.get('tags'), list):
                    existing.update(str(x).strip().lower() for x in t['tags'] if str(x).strip())
                for sid in t.get('sites', []):
                    tag = site_names.get(sid)
                    if not tag or tag.lower() in existing:
                        continue
                    by_site[tag] = by_site.get(tag, 0) + 1
                    target = tr_plan if t['hash'].startswith('tr:') else qb_plan
                    target.setdefault(tag, []).append(t['hash'])
        total_ops = sum(by_site.values())
        if req.dry_run or total_ops == 0:
            return {'ok': True, 'dry_run': True, 'tasks_to_tag': total_ops,
                    'sites': len(by_site), 'by_site': dict(sorted(by_site.items(), key=lambda kv: -kv[1]))}
        tagged = 0
        if qb_plan:
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('qBittorrent 未连接或未配置')
            qb = qb_factory()(config)
            try:
                for tag, hashes in qb_plan.items():
                    tagged += qb.update_tags(hashes, action='add', tags=[tag])['updated']
            finally:
                qb.close()
        if tr_plan:
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                for tag, hashes in tr_plan.items():
                    tagged += tr.update_tags(hashes, action='add', tags=[tag])['updated']
            finally:
                tr.close()
        with state.lock:
            if state.snapshot:
                store_snapshot({**state.snapshot, 'needs_refresh': True,
                                'refresh_reason': '已按已识别站点补打标签，请同步下载器变化。'})
        return {'ok': True, 'dry_run': False, 'tagged': tagged, 'sites': len(by_site), 'by_site': by_site}

    @router.get('/api/client/torrents')
    def client_torrents(
        client_id: str = 'all',
        status: str = '',
        tracker: str = '',
        tag: str = '',
        dir: str = '',
        q: str = '',
        sort: str = 'added_on',
        order: str = 'desc',
        page: int = 1,
        limit: int = 100,
        force: bool = False,
    ):
        state = current_state()
        with state.lock:
            config = state.connection.model_copy(deep=True)
        return hub.query(
            config,
            client_id=client_id,
            status=status,
            tracker=tracker,
            tag=tag,
            save_dir=dir,
            q=q,
            sort=sort,
            order=order,
            page=page,
            limit=limit,
            force=force,
        )

    @router.post('/api/client/action')
    def client_action(req: ClientTorrentActionRequest):
        state = current_state()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
        qb_hashes = [h for h in req.hashes if not str(h).startswith('tr:')]
        tr_hashes = [h for h in req.hashes if str(h).startswith('tr:')]
        if req.client_id == 'transmission' and not tr_hashes:
            tr_hashes = ['tr:' + h for h in qb_hashes]
            qb_hashes = []

        acted = 0
        if qb_hashes:
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('qBittorrent 未连接或未配置')
            qb = qb_factory()(config)
            try:
                qb.login()
                for i in range(0, len(qb_hashes), 200):
                    chunk = qb_hashes[i:i + 200]
                    if req.action == 'start':
                        qb.start_tasks(chunk)
                    elif req.action == 'pause':
                        qb.pause_tasks(chunk)
                    elif req.action == 'recheck':
                        qb.recheck_tasks(chunk)
                    elif req.action == 'reannounce':
                        qb.reannounce_tasks(chunk)
                    elif req.action == 'delete_task':
                        qb.delete_tasks(chunk)
                    acted += len(chunk)
            finally:
                qb.close()

        if tr_hashes:
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                tr.login()
                for i in range(0, len(tr_hashes), 200):
                    chunk = tr_hashes[i:i + 200]
                    if req.action == 'start':
                        tr.start_torrents(chunk)
                    elif req.action == 'pause':
                        tr.stop_torrents(chunk)
                    elif req.action == 'recheck':
                        tr.verify_torrents(chunk)
                    elif req.action == 'reannounce':
                        tr.reannounce_torrents(chunk)
                    elif req.action == 'delete_task':
                        tr.delete_tasks(chunk)
                    acted += len(chunk)
            finally:
                tr.close()

        hub.invalidate(config)
        if req.action == 'delete_task' and acted > 0:
            removed_set = set(qb_hashes) | set(tr_hashes)
            with state.lock:
                snap = state.snapshot
                if snap and isinstance(snap.get('torrents'), list):
                    kept_torrents = [t for t in snap['torrents'] if t.get('hash') not in removed_set]
                    if len(kept_torrents) != len(snap['torrents']):
                        next_snap = {**snap, 'torrents': kept_torrents}
                        if isinstance(snap.get('files'), dict):
                            next_snap['files'] = {k: v for k, v in snap['files'].items() if k not in removed_set}
                        if isinstance(snap.get('details'), dict):
                            next_snap['details'] = {k: v for k, v in snap['details'].items() if k not in removed_set}
                        store_snapshot(next_snap)
        return {'ok': True, 'action': req.action, 'count': acted}

    @router.get('/api/client/torrent-detail')
    def client_torrent_detail(client_id: str, hash: str):
        state = current_state()
        with state.lock:
            config = state.connection.model_copy(deep=True)
        cid = str(client_id or '').strip().lower()
        h = str(hash or '').strip()
        if not h:
            raise ValueError('缺少任务 hash')
        files, trackers, peers = [], [], []
        if cid == 'transmission' or h.startswith('tr:'):
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                tr.login()
                ident = h if h.startswith('tr:') else 'tr:' + h
                files = tr.files(ident)
                trackers = tr.trackers(ident)
                peers = tr.peers(ident)
            finally:
                tr.close()
        else:
            if not config.qb_enabled or not config.qb_url:
                raise ValueError('qBittorrent 未连接或未配置')
            qb = qb_factory()(config)
            try:
                qb.login()
                raw_h = h[3:] if h.startswith('tr:') else h
                files = qb.files(raw_h)
                trackers = qb.trackers(raw_h)
                try:
                    peers = qb.peers(raw_h)
                except Exception:
                    peers = []
            finally:
                qb.close()
        return {
            'files': files[:500],
            'file_total': len(files),
            'trackers': trackers,
            'peers': peers[:200],
            'peer_total': len(peers),
            'siblings': hub.siblings(h),
        }

    @router.post('/api/client/speed-limits')
    def client_speed_limits(req: ClientSpeedLimitRequest):
        state = current_state()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
        want = str(req.client_id or 'all').strip().lower()
        updated = {}
        if want in ('all', 'qb') and config.qb_enabled and config.qb_url:
            qb = qb_factory()(config)
            try:
                qb.login()
                updated['qb'] = qb.set_speed_limits(
                    toggle_alt=req.toggle_alt, alt_enabled=req.alt_enabled,
                    dl_limit_kib=req.dl_limit_kib, up_limit_kib=req.up_limit_kib,
                )
            finally:
                qb.close()
        if want in ('all', 'transmission') and config.transmission_enabled and config.transmission_url:
            tr = tr_factory()(config)
            try:
                tr.login()
                updated['transmission'] = tr.set_speed_limits(
                    toggle_alt=req.toggle_alt, alt_enabled=req.alt_enabled,
                    dl_limit_kib=req.dl_limit_kib, up_limit_kib=req.up_limit_kib,
                )
            finally:
                tr.close()
        hub.invalidate(config)
        return {'ok': True, 'limits': updated}

    @router.get('/api/client/preferences')
    def client_get_preferences(client_id: str = 'all'):
        state = current_state()
        with state.lock:
            config = state.connection.model_copy(deep=True)
        want = str(client_id or 'all').strip().lower()
        prefs = {}
        if want in ('all', 'qb') and config.qb_enabled and config.qb_url:
            qb = qb_factory()(config)
            try:
                qb.login()
                prefs['qb'] = qb.get_preferences()
            finally:
                qb.close()
        if want in ('all', 'transmission') and config.transmission_enabled and config.transmission_url:
            tr = tr_factory()(config)
            try:
                tr.login()
                prefs['transmission'] = tr.get_preferences()
            finally:
                tr.close()
        return {'preferences': prefs}

    @router.post('/api/client/preferences')
    def client_set_preferences(req: ClientPreferencesUpdate):
        state = current_state()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
        cid = str(req.client_id or 'qb').strip().lower()
        if cid == 'transmission':
            if not config.transmission_enabled or not config.transmission_url:
                raise ValueError('Transmission 未连接或未配置')
            tr = tr_factory()(config)
            try:
                tr.login()
                pref = tr.set_preferences(req)
                hub.invalidate(config)
                return {'ok': True, 'preference': pref}
            finally:
                tr.close()
        if not config.qb_enabled or not config.qb_url:
            raise ValueError('qBittorrent 未连接或未配置')
        qb = qb_factory()(config)
        try:
            qb.login()
            pref = qb.set_preferences(req)
            hub.invalidate(config)
            return {'ok': True, 'preference': pref}
        finally:
            qb.close()

    @router.get('/api/widget/summary')
    def widget_summary():
        state = current_state()
        with state.lock:
            config = state.connection.model_copy(deep=True)
        return hub.widget_summary(config)

    @router.get('/api/media/poster')
    def media_poster(q: str = '', year: str = ''):
        return lookup_poster(q, year)

    @router.get('/api/logs')
    def runtime_logs(limit: int = 300, level: str = 'all', q: str = ''):
        return get_logs(limit=limit, level=level, q=q)

    return router
