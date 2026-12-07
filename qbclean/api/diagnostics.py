"""Diagnostic routes with injected device adapters; never own a second job lock."""
from fastapi import APIRouter


def create_router(*, state, idle_required, start_job, current_roots,
                  connection_scope, collect, support_export):
    router = APIRouter()

    @router.get('/api/diagnostics')
    def diagnostic_result():
        return state.diagnostic_report


    @router.post('/api/diagnostics')
    def run_diagnostics():
        with state.lock:
            idle_required()
            config = state.connection.model_copy(deep=True)
            roots = current_roots()
            identity = connection_scope(config)
            def work(progress):
                report = collect(config, roots, progress)
                with state.lock:
                    if connection_scope(state.connection) == identity:
                        state.diagnostic_report = report
            return start_job('连接与目录诊断', work, kind='diagnostics')


    @router.get('/api/diagnostics/export')
    def export_diagnostics():
        with state.lock:
            return support_export(state.diagnostic_report, state.snapshot, state.policy)

    return router
