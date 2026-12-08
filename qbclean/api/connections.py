"""Downloader and NAS SSH connection configuration, reachability checks, and fingerprint control."""
from typing import Literal

from fastapi import APIRouter, HTTPException

from ..downloaders import source_manifest
from ..models import Connection


def create_router(*, current_state, idle_required, save, save_credentials=None, qb_factory, tr_factory, nas_factory, inspect_host_fn):
    router = APIRouter()

    @router.post("/api/connection")
    def connection(value: Connection):
        state = current_state()
        with state.lock:
            idle_required()
            for key in ('qb', 'transmission'):
                if getattr(value, key + '_enabled') and not getattr(value, key + '_url'):
                    raise ValueError('请填写已启用下载器的管理地址')
            if not value.qb_enabled:
                value.qb_password = ""
            elif value.qb_url == state.connection.qb_url and value.qb_username == state.connection.qb_username and not value.qb_password:
                value.qb_password = state.connection.qb_password
            if not value.transmission_enabled:
                value.transmission_password = ""
            elif value.transmission_url == state.connection.transmission_url and value.transmission_username == state.connection.transmission_username and not value.transmission_password:
                value.transmission_password = state.connection.transmission_password
            if not value.ssh_enabled:
                value.ssh_password = ""
                value.ssh_fingerprint = ""
            else:
                if (value.ssh_host, value.ssh_port) != (state.connection.ssh_host, state.connection.ssh_port):
                    if value.ssh_fingerprint == state.connection.ssh_fingerprint:
                        value.ssh_fingerprint = ""
                elif not value.ssh_fingerprint and state.connection.ssh_fingerprint:
                    value.ssh_fingerprint = state.connection.ssh_fingerprint
                if (value.ssh_host, value.ssh_port, value.ssh_username) == (state.connection.ssh_host, state.connection.ssh_port, state.connection.ssh_username) and not value.ssh_password:
                    value.ssh_password = state.connection.ssh_password
            old_sources, new_sources = source_manifest(state.connection), source_manifest(value)
            nas_changed = (value.ssh_enabled, value.ssh_host, value.ssh_port, value.ssh_username) != (state.connection.ssh_enabled, state.connection.ssh_host, state.connection.ssh_port, state.connection.ssh_username)
            changed_sources = {key for key in old_sources.keys() | new_sources.keys() if old_sources.get(key) != new_sources.get(key)}
            state.connection = value
            state.connection_status.reset()
            state.diagnostic_report = None
            save("connection.json", value.public())
            if save_credentials:
                save_credentials(value)
            state.plans.clear()
            if nas_changed:
                state.disk_cache = None
                save("disk-cache.json", None)
            if changed_sources or nas_changed:
                snap = state.snapshot
                if snap:
                    kept = [t for t in snap['torrents'] if t.get('client_id', 'transmission' if t['hash'].startswith('tr:') else 'qb') not in changed_sources]
                    ids = {t['hash'] for t in kept}
                    snap = {**snap, 'torrents': kept, 'needs_refresh': True, 'files_complete': False,
                            'refresh_reason': '连接范围已变化，请同步下载器变化后继续审核。'}
                    for key in ('files', 'details', 'detail_errors', 'file_checked_at', 'tracker_checked_at'):
                        snap[key] = {h: v for h, v in snap.get(key, {}).items() if h in ids}
                    snap['trackers'] = [{**t, 'hashes': [h for h in t['hashes'] if h in ids]} for t in snap.get('trackers', []) if ids.intersection(t['hashes'])]
                    snap['downloaders'] = [d for d in snap.get('downloaders', []) if d['id'] not in changed_sources]
                    if nas_changed:
                        snap['disk'] = None
                    if not kept:
                        snap = None
                state.snapshot = snap
                state.view_cache = state.structure_cache = state.media_view_cache = None
                save('snapshot.json', snap)
                if snap is None:
                    state.disk_cache = None
                    save('disk-cache.json', None)
        return {"ok": True, "connection": value.public()}

    @router.get('/api/connection/status')
    def connection_status():
        return current_state().connection_status.view()

    @router.post('/api/connection/check')
    def connection_check(force: bool = False, service: Literal['qb', 'transmission', 'nas'] | None = None):
        state = current_state()
        with state.lock:
            if state.shutting_down or state.job and state.job.get('status') == 'running':
                return {**state.connection_status.view(), 'deferred': True}
            config = state.connection.model_copy(deep=True)
            generation = state.connection_status.generation
        result = state.connection_status.check(config, qb_factory(), nas_factory, force=force,
                                               expected_generation=generation, transmission_factory=tr_factory(),
                                               service=service)
        return {**result, 'ssh_fingerprint': state.connection.ssh_fingerprint}

    @router.post("/api/ssh/host")
    def ssh_host():
        state = current_state()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
        try:
            return inspect_host_fn()(config)
        except Exception as exc:
            raise HTTPException(400, f"无法读取 SSH 主机密钥：{type(exc).__name__}") from None

    @router.post("/api/ssh/reset-fingerprint")
    def ssh_reset_fingerprint():
        state = current_state()
        with state.lock:
            idle_required()
            state.connection.ssh_fingerprint = ""
            save("connection.json", state.connection.public())
            state.connection_status.reset()
            return {"ok": True, "connection": state.connection.public()}

    @router.post("/api/ssh/test")
    def ssh_test():
        state = current_state()
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
        try:
            with nas_factory(config) as nas:
                result = nas.run({"op": "probe"})
            return {**result, "fingerprint": config.ssh_fingerprint or state.connection.ssh_fingerprint}
        except Exception as exc:
            raise HTTPException(400, str(exc) if isinstance(exc, (ValueError, RuntimeError)) else f"SSH 连接失败：{type(exc).__name__}。请检查地址、用户名和密码。") from None

    return router
