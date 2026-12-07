"""Local execution records. Cleanup and verification still use the shared job runner."""
from fastapi import APIRouter, HTTPException

from .. import history as execution_history, operations


def create_router(*, current_state, data_directory, idle_required, read, save,
                  reconcile, verify):
    router = APIRouter()

    def running(state):
        return bool(state.job and state.job['status'] == 'running'
                    and (state.job.get('kind') == 'execute' or state.job.get('title') == '执行审核清单'))

    @router.get('/api/report')
    def report():
        state = current_state()
        with state.lock:
            return state.report

    @router.get('/api/history')
    def history():
        state = current_state()
        with state.lock:
            return execution_history.records(data_directory, state.report, running(state))

    @router.get('/api/history/stats')
    def history_stats():
        state = current_state()
        with state.lock:
            return execution_history.totals(data_directory, state.report)

    @router.get('/api/history/{ident}')
    def history_detail(ident: str):
        state = current_state()
        with state.lock:
            result = execution_history.detail(data_directory, ident, state.report, running(state))
            if result is None:
                raise HTTPException(404, '未找到这条清理记录')
            return result

    @router.post('/api/history/{ident}/reconcile')
    def reconcile_history(ident: str):
        return reconcile(ident)

    @router.post('/api/history/{ident}/verify')
    def verify_history(ident: str):
        return verify(ident)

    @router.delete('/api/history/{ident}')
    def delete_history(ident: str):
        state = current_state()
        with state.lock:
            idle_required()
            value = execution_history.detail(data_directory, ident, state.report)
            if value is None:
                raise HTTPException(404, '未找到这条清理记录')
            if operations.pending(value['raw']) or value['raw'].get('pending_metadata'):
                raise ValueError('这条记录仍有结果待核实，请先核对结果再删除历史')
            totals = read('history-archived-totals.json', {})
            totals[ident] = execution_history.totals_entry(value)
            # Persist lifetime counters before removing their source records.
            save('history-archived-totals.json', totals, durable=True)
            for prefix in ('execution-', 'plan-'):
                (data_directory / (prefix + ident + '.json')).unlink(missing_ok=True)
            state.plans.pop(ident, None)
            if state.report and state.report.get('plan_id') == ident:
                state.report = None
                (data_directory / 'last_report.json').unlink(missing_ok=True)
        return {'ok': True}

    return router
