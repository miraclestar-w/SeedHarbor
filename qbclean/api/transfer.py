"""qBittorrent -> Transmission transfer API routes."""
import threading
from fastapi import APIRouter, HTTPException

from ..models import TransferCleanupFailedRequest, TransferCleanupSourceRequest, TransferExecuteRequest, TransferPreviewRequest, TransferResetLedgerRequest
from .. import transfer as transfer_engine
from .. import fast_transfer as fast_transfer_engine


def create_router(*, current_state, idle_required, start_job, data_view, save, qb_factory, tr_factory):
    router = APIRouter()

    @router.get('/api/transfer/endpoints')
    def transfer_endpoints():
        state = current_state()
        with state.lock:
            endpoints = transfer_engine.list_transfer_endpoints(state.connection)
            return {
                **endpoints,
                'last_report': state.transfer_report,
                'history_count': len(state.transfer_history),
                'ledger_count': len(state.transfer_ledger),
                'path_maps': list(state.policy.path_maps or ()),
            }

    @router.get('/api/transfer/history')
    def transfer_history():
        state = current_state()
        with state.lock:
            return {'records': list(state.transfer_history)}

    @router.get('/api/transfer/fast-probe')
    def transfer_fast_probe(source_id: str = 'qb', target_id: str = 'transmission'):
        state = current_state()
        with state.lock:
            connection = state.connection.model_copy(deep=True)
        return fast_transfer_engine.probe_fast_transfer_env(
            connection=connection,
            source_id=source_id,
            target_id=target_id,
            qb_factory=qb_factory(),
            tr_factory=tr_factory(),
        )

    @router.post('/api/transfer/preview')
    def transfer_preview(req: TransferPreviewRequest):
        state = current_state()
        with state.lock:
            connection = state.connection.model_copy(deep=True)
            ledger = dict(state.transfer_ledger)
            view = data_view()
        return transfer_engine.preview_transfer(
            connection=connection,
            source_id=req.source_id,
            target_id=req.target_id,
            path_rules=req.path_rules,
            qb_factory=qb_factory(),
            tr_factory=tr_factory(),
            ledger=ledger,
            hashes=req.hashes,
            resource_ids=req.resource_ids,
            site_id=req.site_id,
            tag_filter=req.tag_filter,
            dir_filter=req.dir_filter,
            min_idle_days=req.min_idle_days,
            data_view=view,
            skip_transferred=req.skip_transferred,
            skip_dead=req.skip_dead,
        )

    @router.post('/api/transfer/execute')
    def transfer_execute(req: TransferExecuteRequest):
        state = current_state()
        with state.lock:
            idle_required()
            connection = state.connection.model_copy(deep=True)
            cancel_event = threading.Event()
            state.transfer_cancel = cancel_event

            def save_ledger(updated):
                with state.lock:
                    state.transfer_ledger = dict(updated)
                    save('transfer-ledger.json', state.transfer_ledger)

            def work(progress):
                partial_report = None
                persisted = False

                def _capture_report(rep):
                    nonlocal partial_report
                    partial_report = rep

                def _persist_report(rep):
                    nonlocal persisted
                    if persisted or not rep:
                        return
                    persisted = True
                    with state.lock:
                        state.transfer_report = rep
                        save('transfer-last-report.json', rep)
                        entry = {
                            'id': f"tr-{int(rep.get('started_at', 0))}",
                            'source_id': rep.get('source_id'),
                            'target_id': rep.get('target_id'),
                            'switch_mode': rep.get('switch_mode'),
                            'started_at': rep.get('started_at'),
                            'finished_at': rep.get('finished_at'),
                            'cancelled': bool(rep.get('cancelled')),
                            'summary': rep.get('summary') or {},
                            'counts_before': rep.get('counts_before'),
                            'counts_after': rep.get('counts_after'),
                            'items': (rep.get('items') or [])[:100],
                        }
                        state.transfer_history = [entry, *state.transfer_history][:50]
                        save('transfer-history.json', state.transfer_history)

                try:
                    if req.fast_mode:
                        report = fast_transfer_engine.execute_fast_transfer(
                            connection=connection,
                            source_id=req.source_id,
                            target_id=req.target_id,
                            hashes=req.hashes,
                            path_rules=req.path_rules,
                            tr_config_dir=req.tr_config_dir,
                            tr_stop_cmd=req.tr_stop_cmd,
                            tr_start_cmd=req.tr_start_cmd,
                            switch_mode=req.switch_mode,
                            sync_tags=req.sync_tags,
                            sync_category_as_label=req.sync_category_as_label,
                            extra_label=req.extra_label,
                            skip_transferred=req.skip_transferred,
                            qb_factory=qb_factory(),
                            tr_factory=tr_factory(),
                            ledger=dict(state.transfer_ledger),
                            save_ledger=save_ledger,
                            progress=progress,
                            cancel_event=cancel_event,
                            on_report=_capture_report,
                        )
                    else:
                        report = transfer_engine.execute_transfer(
                            connection=connection,
                            source_id=req.source_id,
                            target_id=req.target_id,
                            hashes=req.hashes,
                            path_rules=req.path_rules,
                            switch_mode=req.switch_mode,
                            sync_tags=req.sync_tags,
                            sync_category_as_label=req.sync_category_as_label,
                            extra_label=req.extra_label,
                            verify_concurrency=req.verify_concurrency,
                            skip_transferred=req.skip_transferred,
                            qb_factory=qb_factory(),
                            tr_factory=tr_factory(),
                            ledger=dict(state.transfer_ledger),
                            save_ledger=save_ledger,
                            progress=progress,
                            cancel_event=cancel_event,
                            on_report=_capture_report,
                        )
                    _persist_report(report)
                    s = report['summary']
                    has_fail = (s.get('verify_failed', 0) + s.get('error', 0)) > 0
                    title = 'SeedHarbor 转种完成（有失败项）' if has_fail else 'SeedHarbor 转种迁移完成'
                    body = (
                        f"成功 {s.get('ok', 0)} 个，跳过 {s.get('skip', 0)} 个，"
                        f"校验未通过 {s.get('verify_failed', 0)} 个，错误 {s.get('error', 0)} 个"
                        + ('（已中途取消）' if report.get('cancelled') else '')
                    )
                    state.notifier.dispatch(state.notifications, 'transfer', title=title, body=body, is_error=has_fail)
                finally:
                    if not persisted and partial_report and (partial_report.get('summary') or {}).get('ok', 0) > 0:
                        _persist_report(partial_report)
                    with state.lock:
                        if state.transfer_cancel is cancel_event:
                            state.transfer_cancel = None

            return start_job('执行 qB → TR 转种迁移', work, kind='transfer')

    @router.post('/api/transfer/cancel')
    def transfer_cancel():
        state = current_state()
        with state.lock:
            ev = state.transfer_cancel
            if not ev:
                raise HTTPException(409, '当前没有正在运行的转种任务')
            ev.set()
            return {'ok': True, 'message': '已请求取消：当前校验中的任务完成后将停止派发新任务'}

    @router.post('/api/transfer/cleanup-failed')
    def transfer_cleanup_failed(req: TransferCleanupFailedRequest):
        state = current_state()
        with state.lock:
            idle_required()
            connection = state.connection.model_copy(deep=True)
        result = transfer_engine.cleanup_failed_tr(
            connection=connection,
            target_id=req.target_id,
            hashes=req.hashes,
            tr_factory=tr_factory(),
        )
        return {'ok': True, **result}

    @router.post('/api/transfer/cleanup-source')
    def transfer_cleanup_source(req: TransferCleanupSourceRequest):
        state = current_state()
        with state.lock:
            idle_required()
            connection = state.connection.model_copy(deep=True)
        result = transfer_engine.cleanup_source_qb(
            connection=connection,
            source_id=req.source_id,
            hashes=req.hashes,
            qb_factory=qb_factory(),
        )
        with state.lock:
            if state.transfer_report and state.transfer_report.get('paused_source_hashes'):
                drop = set(str(h).lower() for h in req.hashes)
                state.transfer_report['paused_source_hashes'] = [
                    h for h in state.transfer_report['paused_source_hashes'] if str(h).lower() not in drop
                ]
                save('transfer-last-report.json', state.transfer_report)
        return {'ok': True, **result}

    @router.post('/api/transfer/reset-ledger')
    def transfer_reset_ledger(req: TransferResetLedgerRequest):
        state = current_state()
        with state.lock:
            idle_required()
            removed = 0
            if req.hashes:
                for h in req.hashes:
                    raw_h = transfer_engine.strip_client_prefix(h, req.source_id)
                    key = transfer_engine.ledger_key(req.source_id, req.target_id, raw_h)
                    if key in state.transfer_ledger:
                        state.transfer_ledger.pop(key, None)
                        removed += 1
            else:
                prefix = f'{req.source_id}->{req.target_id}:'
                for key in list(state.transfer_ledger.keys()):
                    if key.startswith(prefix):
                        state.transfer_ledger.pop(key, None)
                        removed += 1
            if removed:
                save('transfer-ledger.json', state.transfer_ledger)
            return {'ok': True, 'removed': removed}

    return router
