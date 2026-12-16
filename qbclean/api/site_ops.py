"""API routes for site account sync, daily attendance check-in, federated search, and PTD backup import."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .. import credentials, log_buffer
from ..ptd_import import parse_ptd_backup
from ..site_adapters import (
    SiteAdapterError,
    build_site_adapter,
    infer_adapter_mode,
    resolve_site_base_url,
)


class SiteCredentialUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    site_id: str = Field(min_length=1, max_length=512)
    auth_mode: str = Field(default='auto', max_length=32)
    api_key: str | None = Field(default=None, max_length=2048)
    cookie: str | None = Field(default=None, max_length=16384)
    user_agent: str | None = Field(default=None, max_length=512)
    attendance_path: str | None = Field(default=None, max_length=256)
    clear: StrictBool = False


class SiteBatchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    site_ids: list[str] = Field(default_factory=list, max_length=200)


class SiteSearchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=200)
    site_ids: list[str] = Field(default_factory=list, max_length=100)
    free_only: StrictBool = False
    limit_per_site: int = Field(default=30, ge=5, le=100)


class SiteTorrentPushRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    site_id: str = Field(min_length=1, max_length=512)
    download_token: str = Field(min_length=1, max_length=4096)
    downloader: str = Field(default='qb', pattern='^(qb|transmission)$')
    save_path: str = Field(default='', max_length=1024)
    category: str = Field(default='', max_length=256)
    tags: list[str] = Field(default_factory=list, max_length=32)
    paused: StrictBool = False


class PtdImportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    filename: str = Field(default='ptd-backup.zip', max_length=256)
    content_base64: str = Field(min_length=1, max_length=28 * 1024 * 1024)
    import_directory: StrictBool = True
    import_credentials: StrictBool = True
    import_snapshots: StrictBool = True
    overwrite_credentials: StrictBool = True


def register_site_ops_routes(
    app,
    *,
    current_state: Callable[[], Any],
    data_dir: Callable[[], Any],
    save_json: Callable[[str, Any], None],
    settings_writable_required: Callable[[], None],
    idle_required: Callable[[], None],
    qb_factory: Callable[[], Any],
    tr_factory: Callable[[], Any],
    adapter_factory: Callable[..., Any] = build_site_adapter,
) -> APIRouter:
    router = APIRouter()

    def _directory_map(state) -> dict[str, dict[str, Any]]:
        return {entry['site_id']: entry for entry in state.site_directory.get('sites', [])}

    def _target_site_ids(state, requested_ids: list[str], creds: dict[str, dict[str, str]]) -> list[str]:
        if requested_ids:
            return [sid for sid in dict.fromkeys(requested_ids) if sid in creds]
        ordered = [
            entry['site_id']
            for entry in state.site_directory.get('sites', [])
            if entry.get('enabled', True) and entry['site_id'] in creds
        ]
        for sid in creds:
            if sid not in ordered:
                ordered.append(sid)
        return ordered

    def _build_for(state, site_id: str, cred: dict[str, str]):
        entry = _directory_map(state).get(site_id, {})
        return adapter_factory(
            site_id, site_name=entry.get('name', ''), homepage=entry.get('homepage', ''), credential=cred,
        )

    @router.get('/api/site-ops/status')
    def site_ops_status():
        state = current_state()
        root = data_dir()
        with state.lock:
            summaries = credentials.site_credential_summaries(root)
            detected_modes: dict[str, str] = {}
            for entry in state.site_directory.get('sites', []):
                sid = entry['site_id']
                cfg_mode = str((summaries.get(sid) or {}).get('auth_mode') or 'auto')
                detected_modes[sid] = infer_adapter_mode(sid, entry.get('homepage', ''), cfg_mode)
            return {
                'credentials': summaries,
                'detected_modes': detected_modes,
                'accounts': state.site_accounts.get('accounts', {}),
                'checkins': state.site_accounts.get('checkins', {}),
            }

    @router.post('/api/site-ops/config')
    def save_site_ops_config(req: SiteCredentialUpdate):
        state = current_state()
        root = data_dir()
        with state.lock:
            settings_writable_required()
            try:
                credentials.save_site_credential(
                    root, req.site_id, auth_mode=req.auth_mode, api_key=req.api_key,
                    cookie=req.cookie, user_agent=req.user_agent,
                    attendance_path=req.attendance_path, clear=req.clear,
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            if req.clear:
                accounts = dict(state.site_accounts.get('accounts', {}))
                checkins = dict(state.site_accounts.get('checkins', {}))
                accounts.pop(req.site_id, None)
                checkins.pop(req.site_id, None)
                state.site_accounts = {'accounts': accounts, 'checkins': checkins}
                save_json('site-accounts.json', state.site_accounts)
        log_buffer.record_event('INFO', 'site-ops', f'Updated site credential config for {req.site_id}')
        return site_ops_status()

    @router.post('/api/site-ops/import-ptd')
    def import_ptd_backup(req: PtdImportRequest):
        state = current_state()
        root = data_dir()
        try:
            raw_bytes = base64.b64decode(req.content_base64, validate=True)
        except Exception:
            raise HTTPException(400, '备份文件编码无效，请重新选择文件上传') from None
        try:
            parsed = parse_ptd_backup(raw_bytes, req.filename)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

        entries = parsed['sites']
        sites_added = 0
        sites_updated = 0
        creds_imported = 0
        creds_skipped = 0
        snapshots_imported = 0

        with state.lock:
            settings_writable_required()
            dir_sites = [dict(s) for s in state.site_directory.get('sites', [])]
            dir_by_id = {s['site_id']: idx for idx, s in enumerate(dir_sites)}
            existing_creds = credentials.load_site_credentials(root)
            accounts = dict(state.site_accounts.get('accounts', {}))

            for item in entries:
                sid = item['site_id']
                if req.import_directory:
                    if sid in dir_by_id:
                        cur = dir_sites[dir_by_id[sid]]
                        changed = False
                        if not cur.get('homepage') and item['homepage']:
                            cur['homepage'] = item['homepage']
                            changed = True
                        if changed:
                            sites_updated += 1
                    else:
                        if item['homepage'] or not sid.startswith('local:'):
                            dir_by_id[sid] = len(dir_sites)
                            dir_sites.append({
                                'site_id': sid,
                                'name': item['name'],
                                'homepage': item['homepage'],
                                'category': item.get('category', ''),
                                'note': 'PTD 导入',
                                'enabled': bool(item['enabled']),
                            })
                            sites_added += 1

                if req.import_credentials and (item['api_key'] or item['cookie']):
                    has_existing = sid in existing_creds and (
                        existing_creds[sid].get('api_key') or existing_creds[sid].get('cookie')
                    )
                    if has_existing and not req.overwrite_credentials:
                        creds_skipped += 1
                    else:
                        credentials.save_site_credential(
                            root,
                            sid,
                            auth_mode=item['auth_mode'],
                            api_key=item['api_key'] if item['api_key'] else None,
                            cookie=item['cookie'] if item['cookie'] else None,
                            user_agent=item['user_agent'] if item['user_agent'] else None,
                            attendance_path=item['attendance_path'] if item['attendance_path'] else None,
                        )
                        creds_imported += 1

                if req.import_snapshots and item.get('snapshot'):
                    prev_snap = accounts.get(sid)
                    if not prev_snap or prev_snap.get('error') or not prev_snap.get('synced_at'):
                        accounts[sid] = item['snapshot']
                        snapshots_imported += 1

            if req.import_directory and (sites_added or sites_updated):
                state.site_directory = {'revision': uuid.uuid4().hex, 'sites': dir_sites}
                save_json('site-directory.json', state.site_directory)
            if req.import_snapshots and snapshots_imported:
                state.site_accounts = {**state.site_accounts, 'accounts': accounts}
                save_json('site-accounts.json', state.site_accounts)

        log_buffer.record_event(
            'INFO',
            'site-ops',
            f'Imported PTD backup: sites=+{sites_added}/~{sites_updated}, creds={creds_imported}, snapshots={snapshots_imported}',
        )
        return {
            'ok': True,
            'summary': {
                'total_parsed': len(entries),
                'sites_added': sites_added,
                'sites_updated': sites_updated,
                'credentials_imported': creds_imported,
                'credentials_skipped': creds_skipped,
                'snapshots_imported': snapshots_imported,
            },
            'directory': state.site_directory,
            **site_ops_status(),
        }

    @router.post('/api/site-ops/sync')
    def sync_site_accounts(req: SiteBatchRequest):
        state = current_state()
        root = data_dir()
        with state.lock:
            creds = credentials.load_site_credentials(root)
            targets = _target_site_ids(state, req.site_ids, creds)
        if not targets:
            raise HTTPException(400, '请先为至少一个站点配置 Cookie 或 API Key')

        results: dict[str, dict[str, Any]] = {}

        def _worker(sid: str) -> tuple[str, dict[str, Any]]:
            try:
                return sid, _build_for(state, sid, creds[sid]).sync_account().to_dict()
            except SiteAdapterError as exc:
                return sid, {'site_id': sid, 'error': str(exc)}
            except Exception as exc:
                return sid, {'site_id': sid, 'error': f'同步异常：{type(exc).__name__}'}

        with ThreadPoolExecutor(max_workers=min(3, len(targets))) as pool:
            for fut in as_completed([pool.submit(_worker, sid) for sid in targets]):
                sid, payload = fut.result()
                results[sid] = payload

        with state.lock:
            merged = dict(state.site_accounts.get('accounts', {}))
            for sid, payload in results.items():
                if payload.get('error') and sid in merged:
                    merged[sid] = {**merged[sid], 'error': payload['error']}
                else:
                    merged[sid] = payload
            state.site_accounts = {**state.site_accounts, 'accounts': merged}
            save_json('site-accounts.json', state.site_accounts)

        ok_count = sum(1 for item in results.values() if not item.get('error'))
        log_buffer.record_event('INFO', 'site-ops', f'Synced {ok_count}/{len(targets)} site accounts')
        return {'ok': True, 'synced': ok_count, 'total': len(targets), 'results': results, **site_ops_status()}

    @router.post('/api/site-ops/checkin')
    def checkin_sites(req: SiteBatchRequest):
        state = current_state()
        root = data_dir()
        with state.lock:
            creds = credentials.load_site_credentials(root)
            targets = _target_site_ids(state, req.site_ids, creds)
        if not targets:
            raise HTTPException(400, '请先为至少一个站点配置 Cookie 或 API Key')

        results: dict[str, dict[str, Any]] = {}

        def _worker(sid: str) -> tuple[str, dict[str, Any]]:
            try:
                return sid, _build_for(state, sid, creds[sid]).checkin().to_dict()
            except SiteAdapterError as exc:
                return sid, {'site_id': sid, 'status': 'error', 'message': str(exc)}
            except Exception as exc:
                return sid, {'site_id': sid, 'status': 'error', 'message': f'签到异常：{type(exc).__name__}'}

        with ThreadPoolExecutor(max_workers=min(3, len(targets))) as pool:
            for fut in as_completed([pool.submit(_worker, sid) for sid in targets]):
                sid, payload = fut.result()
                results[sid] = payload

        with state.lock:
            merged = dict(state.site_accounts.get('checkins', {}))
            merged.update(results)
            state.site_accounts = {**state.site_accounts, 'checkins': merged}
            save_json('site-accounts.json', state.site_accounts)

        log_buffer.record_event('INFO', 'site-ops', f'Processed check-in for {len(targets)} sites')
        return {'ok': True, 'results': results, **site_ops_status()}

    @router.post('/api/site-ops/search')
    def search_sites(req: SiteSearchRequest):
        state = current_state()
        root = data_dir()
        with state.lock:
            creds = credentials.load_site_credentials(root)
            targets = _target_site_ids(state, req.site_ids, creds)
        if not targets:
            raise HTTPException(400, '请先为至少一个站点配置接入凭据后再聚合搜索')

        items: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        def _worker(sid: str) -> tuple[str, list[dict[str, Any]], str]:
            try:
                rows = _build_for(state, sid, creds[sid]).search(req.query, free_only=req.free_only, limit=req.limit_per_site)
                return sid, [r.to_dict() for r in rows], ''
            except SiteAdapterError as exc:
                return sid, [], str(exc)
            except Exception as exc:
                return sid, [], f'搜索异常：{type(exc).__name__}'

        with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
            for fut in as_completed([pool.submit(_worker, sid) for sid in targets]):
                sid, rows, err = fut.result()
                items.extend(rows)
                if err:
                    entry = _directory_map(state).get(sid, {})
                    errors.append({'site_id': sid, 'site_name': entry.get('name') or sid, 'error': err})

        items.sort(key=lambda r: (1 if r.get('is_free') else 0, r.get('seeders', 0)), reverse=True)
        return {'ok': True, 'query': req.query, 'items': items, 'errors': errors}

    @router.post('/api/site-ops/push')
    def push_site_torrent(req: SiteTorrentPushRequest):
        state = current_state()
        root = data_dir()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
            creds = credentials.load_site_credentials(root)
            cred = creds.get(req.site_id)
            if not cred:
                raise HTTPException(400, '该站点尚未配置接入凭据')
            entry = _directory_map(state).get(req.site_id, {})
            resolve_site_base_url(req.site_id, entry.get('homepage', ''))

        try:
            payload = _build_for(state, req.site_id, cred).fetch_download_payload(req.download_token)
        except SiteAdapterError as exc:
            raise HTTPException(400, str(exc)) from None

        urls: list[str] = []
        raw_files: list[tuple[str, bytes]] = []
        b64_files: list[tuple[str, str]] = []
        if payload.get('mode') == 'url':
            urls.append(str(payload['url']))
        else:
            raw = bytes(payload['content'])
            if len(raw) > 16 * 1024 * 1024:
                raise HTTPException(400, '种子文件体积超过 16 MiB 上限')
            fname = str(payload.get('filename') or f'{req.site_id}.torrent')
            raw_files.append((fname, raw))
            b64_files.append((fname, base64.b64encode(raw).decode('ascii')))

        if req.downloader == 'qb':
            if not config.qb_enabled or not config.qb_url:
                raise HTTPException(400, '请先配置并启用 qBittorrent 连接')
            client = qb_factory()(config)
            try:
                result = client.add_torrents(
                    urls=urls, files=raw_files, save_path=req.save_path,
                    category=req.category, tags=req.tags, paused=req.paused,
                )
            finally:
                client.close()
        else:
            if not config.transmission_enabled or not config.transmission_url:
                raise HTTPException(400, '请先配置并启用 Transmission 连接')
            client = tr_factory()(config)
            try:
                result = client.add_torrents(
                    urls=urls, files=b64_files, save_path=req.save_path,
                    tags=req.tags, paused=req.paused,
                )
            finally:
                client.close()

        log_buffer.record_event('INFO', 'site-ops', f'Pushed torrent from {req.site_id} to {req.downloader}')
        return {'ok': True, **result}

    router.ops = {
        'checkin': lambda site_ids: checkin_sites(SiteBatchRequest(site_ids=site_ids)),
        'sync': lambda site_ids: sync_site_accounts(SiteBatchRequest(site_ids=site_ids)),
        'search': lambda query, site_ids, free_only, limit: search_sites(
            SiteSearchRequest(query=query, site_ids=site_ids, free_only=free_only, limit_per_site=limit)
        ),
        'push': lambda payload: push_site_torrent(SiteTorrentPushRequest(**payload)),
    }
    app.include_router(router)
    return router
