"""Desktop update endpoints; use the application's existing job and idle guards."""
from fastapi import APIRouter, Request


def create_router(*, state, idle_required, start_job, transfer_body):
    router = APIRouter()

    @router.get('/api/updates')
    def updates_status():
        return state.updates.public()


    @router.post('/api/updates/check')
    def updates_check():
        return state.updates.check()


    @router.post('/api/updates/settings')
    async def updates_settings(request: Request):
        value = await transfer_body(request)
        with state.lock:
            idle_required()
            return state.updates.preferences(value.get('auto_check'), value.get('prereleases'))


    @router.post('/api/updates/install')
    async def updates_install(request: Request):
        value = await transfer_body(request)
        if value.get('confirmation') != '下载并安装' or not isinstance(value.get('version'), str):
            raise ValueError('请先确认要下载并安装的版本。')
        with state.lock:
            idle_required()
            if not state.updates.install_callback:
                raise ValueError('此运行方式不支持桌面自动安装；Docker 请拉取镜像并重建容器。')
            return start_job('下载并安装更新', lambda progress: state.updates.install(value['version'], progress), kind='update')

    return router
