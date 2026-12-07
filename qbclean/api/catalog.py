"""GitHub catalog synchronization, cached site icons, and label-based host matching."""
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .. import catalog_sync
from ..sites import BY_ID, migrate_policy


def create_router(*, current_state, data_directory, idle_required, save, apply_label_matches):
    router = APIRouter()

    @router.get('/api/catalog/status')
    def get_catalog_status():
        return catalog_sync.catalog_status(data_directory)

    @router.post('/api/catalog/sync')
    def sync_catalog():
        state = current_state()
        with state.lock:
            idle_required()
        result = catalog_sync.sync_from_github(data_directory)
        with state.lock:
            if state.snapshot:
                migrated = migrate_policy(state.policy, state.snapshot)
                if migrated != state.policy:
                    state.policy = migrated
                    save('policy.json', migrated.model_dump())
            state.view_cache = state.structure_cache = state.media_view_cache = state.response_cache = None
            state.view_revision = uuid.uuid4().hex
        return result

    @router.get('/api/catalog/icons/{filename}')
    def catalog_icon(filename: str):
        if not catalog_sync.ICON_NAME.fullmatch(filename):
            raise HTTPException(404, '图标不存在')
        target = (data_directory / 'catalog/site-icons' / filename).resolve()
        base = (data_directory / 'catalog/site-icons').resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(404, '图标不存在')
        return FileResponse(target)

    @router.post('/api/sites/match-labels')
    def match_sites_by_labels():
        state = current_state()
        with state.lock:
            idle_required()
            if not state.snapshot:
                raise ValueError('请先读取下载器任务')
            matched = apply_label_matches(state.snapshot)
            return {'matched': len(matched),
                    'mappings': [{'host': host, 'site_id': site_id, 'site_name': BY_ID.get(site_id, {}).get('name', site_id)}
                                 for host, site_id in sorted(matched.items())]}

    return router
