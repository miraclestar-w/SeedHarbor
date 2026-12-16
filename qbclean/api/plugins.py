"""API routes for the MoviePilot-style Plugin Center."""
from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool


class PluginInstallRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    plugin_id: str = Field(min_length=1, max_length=64)


class PluginConfigRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    plugin_id: str = Field(min_length=1, max_length=64)
    enabled: StrictBool = False
    cron: str = Field(default='', max_length=64)
    config: dict[str, Any] = Field(default_factory=dict)


class PluginRepoImportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    manifest_json: str = Field(min_length=2, max_length=128 * 1024)


def register_plugin_routes(
    app,
    *,
    plugin_center,
    settings_writable_required: Callable[[], None],
) -> APIRouter:
    router = APIRouter()

    @router.get('/api/plugins')
    def list_plugins():
        return plugin_center.snapshot()

    @router.post('/api/plugins/install')
    def install_plugin(req: PluginInstallRequest):
        settings_writable_required()
        try:
            return plugin_center.install(req.plugin_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post('/api/plugins/uninstall')
    def uninstall_plugin(req: PluginInstallRequest):
        settings_writable_required()
        return plugin_center.uninstall(req.plugin_id)

    @router.post('/api/plugins/config')
    def config_plugin(req: PluginConfigRequest):
        settings_writable_required()
        try:
            return plugin_center.configure(
                req.plugin_id, enabled=req.enabled, cron=req.cron, config=req.config,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post('/api/plugins/run')
    def run_plugin(req: PluginInstallRequest):
        try:
            return plugin_center.run_plugin(req.plugin_id, manual=True)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post('/api/plugins/repo')
    def import_plugin_repo(req: PluginRepoImportRequest):
        settings_writable_required()
        try:
            payload = json.loads(req.manifest_json)
        except json.JSONDecodeError:
            raise HTTPException(400, '自定义插件清单 JSON 格式无效') from None
        if not isinstance(payload, dict):
            raise HTTPException(400, '自定义插件清单需为 JSON 对象')
        try:
            return plugin_center.import_custom_manifest(payload)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    app.include_router(router)
    return router
