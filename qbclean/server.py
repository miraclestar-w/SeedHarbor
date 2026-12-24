import collections
import gzip
import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Literal
import httpx

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .engine import analyze, file_refs, make_plan, root_paths, discovered_roots, prepare_structure, preflight_tasks, mapped, norm, is_root, safe_state
from .models import (BatchMoveLocation, BatchTagUpdate, BatchTrackerUpdate, BonusRuleUpdate, ColumnFilter, Connection, Execute, FilterPreset, MediaBatch,
                     MediaConfirm, MediaSearch, NotificationSettings, NotificationTestRequest, Policy, ProfileGroupDefinition, ProfileGroupsUpdate, ReleaseGroupMapping,
                     ResourceFilterState, ResourceSites, Selection, SiteProfileUpdate, SiteRule, TableSort, Thresholds,
                     TorrentAdd, TorrentFileUpload, TransferCleanupFailedRequest, TransferCleanupSourceRequest, TransferExecuteRequest, TransferPathRule, TransferPreviewRequest, TransferResetLedgerRequest)
from .connection_status import ConnectionStatus
from .site_profiles import profile_for, profile_groups, GROUPS as PROFILE_GROUPS, CATALOG as PROFILE_CATALOG
from .site_manager import ManagedSite, SiteDirectory, catalog_entries, updated_directory
from .qbit import QBClient, task_fingerprint
from .transmission import TransmissionClient
from .downloaders import DownloaderFleet, source_manifest
from .ssh import NASClient, inspect_host
from .sites import migrate_policy, resolve_site, BY_ID
from .qb_labels import infer_host_aliases
from . import catalog_sync
from . import bonus as bonus_engine
from .log_buffer import install_log_buffer, record_event
install_log_buffer()
from . import credentials
from .media import annotate, TitleLookup, safe_query
from .cache import merge_snapshot, merge_disk, after_cleanup
from .remote import stat_signature
from . import history as execution_history
from . import directory_ledger
from . import operations
from . import disk_scope
from . import results as cleanup_results
from .access import Access
from .runtime import data_directory
from . import diagnostics, settings_transfer
from .treemap import DiskTree
from .updates import UpdateManager
from .notifier import Notifier
from .api import (catalog as catalog_routes, connections as connection_routes,
                  diagnostics as diagnostic_routes, history as history_routes,
                  notifications as notification_routes,
                  torrents as torrent_routes, transfer as transfer_routes,
                  updates as update_routes)

ROOT = Path(__file__).resolve().parent.parent
DATA = data_directory()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
os.chmod(DATA, 0o700)
STATIC = Path(__file__).parent / "static"


_DEFAULT_NAS_CLIENT = NASClient
_DEFAULT_QB_CLIENT = QBClient
DELETE_BATCH_SIZE = 128
ALLOWED_ERROR_FIELDS = frozenset().union(*(
    model.model_fields for model in (
        Connection, Thresholds, SiteRule, Policy, Selection, ResourceSites, Execute,
        ReleaseGroupMapping, ColumnFilter, TableSort, ResourceFilterState,
        SiteProfileUpdate, ProfileGroupDefinition, ProfileGroupsUpdate, FilterPreset, ManagedSite, SiteDirectory,
        MediaSearch, MediaConfirm, MediaBatch, TorrentAdd, TorrentFileUpload,
        BatchTagUpdate, BatchTrackerUpdate, BatchMoveLocation,
        NotificationSettings, NotificationTestRequest,
        TransferPathRule, TransferPreviewRequest, TransferExecuteRequest, TransferCleanupFailedRequest, TransferCleanupSourceRequest, TransferResetLedgerRequest,
    )
))


def save(name, value, *, durable=False):
    target = DATA / name
    temp = target.parent / f"{target.name}.{uuid.uuid4().hex[:8]}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            # Snapshot files contain hundreds of thousands of entries. The C encoder
            # plus one buffered write avoids millions of Python-level dump/write calls.
            f.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')))
            if durable:
                f.flush()
                os.fsync(f.fileno())
        temp.replace(target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    if durable and os.name != 'nt':
        fd = os.open(DATA, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def nas_client(connection):
    if NASClient is not _DEFAULT_NAS_CLIENT or connection.ssh_fingerprint:
        return NASClient(connection)
    host, port = connection.ssh_host, connection.ssh_port

    def remember(fp):
        with state.lock:
            if (state.connection.ssh_host, state.connection.ssh_port) == (host, port) and not state.connection.ssh_fingerprint:
                state.connection.ssh_fingerprint = fp
                save("connection.json", state.connection.public())
        connection.ssh_fingerprint = fp

    return NASClient(connection, on_trust=remember)


def read(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def connection_scope(connection):
    c = connection
    identity = [source_manifest(c), c.ssh_host, c.ssh_port, c.ssh_username, c.ssh_fingerprint]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def scan_excludes(snapshot, policy):
    roots = root_paths({**snapshot, 'torrents': snapshot.get('torrents', [])}, policy)
    protected = {mapped(p, policy) for p in snapshot.get('protected_paths', [])}
    relevant = {p for p in protected if not roots or any(disk_scope.within(p, r) or disk_scope.within(r, p) for r in roots)}
    return sorted(set(policy.exclude_paths) | relevant)


def scoped_snapshot(snapshot, policy, disk):
    roots, excludes = root_paths(snapshot, policy), scan_excludes(snapshot, policy)
    pending = disk_scope.additions(disk, roots, excludes)
    return {**snapshot, 'disk': disk_scope.project(disk, roots, excludes),
            'disk_scope_pending': sorted({r for request in pending for r in request['roots']})}


def cleaned_snapshots(snapshot, disk_cache, report):
    retained = after_cleanup(snapshot, report)
    disk = (retained or {}).get('disk')
    if not disk and disk_cache:
        # A narrowed scope may hide the entire disk snapshot. Confirmed deletes
        # must also update that hidden cache before the old scope is restored.
        disk = after_cleanup({'torrents': [], 'disk': disk_cache}, report)['disk']
    return retained, disk


class State:
    def __init__(self):
        catalog_sync.apply_cached(DATA)
        # Finish a previously confirmed settings import after an interrupted write.
        pending = read('settings-import.pending.json', None)
        if pending and set(pending) == settings_transfer.FILES:
            for name, value in pending.items():
                save(name, value, durable=True)
            (DATA / 'settings-import.pending.json').unlink(missing_ok=True)
        self.token = secrets.token_urlsafe(32)
        self.connection = Connection(**read("connection.json", {}))
        saved_passwords = credentials.load_passwords(DATA)
        if self.connection.qb_enabled and saved_passwords.get("qb_password"):
            self.connection.qb_password = saved_passwords["qb_password"]
        if self.connection.transmission_enabled and saved_passwords.get("transmission_password"):
            self.connection.transmission_password = saved_passwords["transmission_password"]
        if self.connection.ssh_enabled and saved_passwords.get("ssh_password"):
            self.connection.ssh_password = saved_passwords["ssh_password"]
        for dl in self.connection.extra_downloaders:
            if dl.enabled and saved_passwords.get(f"extra_dl:{dl.id}"):
                dl.password = saved_passwords[f"extra_dl:{dl.id}"]
        for host in self.connection.extra_ssh_hosts:
            if host.enabled and saved_passwords.get(f"extra_ssh:{host.id}"):
                host.password = saved_passwords[f"extra_ssh:{host.id}"]
        self.policy = Policy(**read("policy.json", {}))
        self.snapshot = read("snapshot.json", None)
        self.disk_cache = read("disk-cache.json", None) or (self.snapshot or {}).get('disk')
        self.policy = migrate_policy(self.policy, self.snapshot)
        if self.snapshot and self.disk_cache:
            self.disk_cache = {**self.disk_cache, 'roots': self.disk_cache.get('roots', root_paths(self.snapshot, self.policy)),
                               'excludes': self.disk_cache.get('excludes', scan_excludes(self.snapshot, self.policy))}
        if self.snapshot and self.disk_cache:
            self.snapshot = scoped_snapshot(self.snapshot, self.policy, self.snapshot.get('disk') or self.disk_cache)
        self.observations = read("observations.json", {})
        raw_bonus_rules = read("bonus-rules.json", {})
        self.bonus_rules = raw_bonus_rules if isinstance(raw_bonus_rules, dict) else {}
        self.plans = {}
        self.job = None
        self.lock = threading.RLock()
        self.shutting_down = bool(os.environ.get('QBCLEAN_UPDATE_TRIAL'))
        self.report = read("last_report.json", None)
        # A crash can occur between the durable journal and the cache write.
        for path in DATA.glob('execution-*.json'):
            candidate = execution_history.load(path)
            if candidate and candidate.get('checkpoint_at', 0) > (self.report or {}).get('checkpoint_at', 0):
                self.report = candidate
        if (self.report and self.report.get('operations') and self.snapshot
                and self.report.get('scope') == connection_scope(self.connection)
                and self.snapshot.get('cleanup_checkpoint', 0) < self.report.get('checkpoint_at', 0)):
            self.snapshot, self.disk_cache = cleaned_snapshots(self.snapshot, self.disk_cache, self.report)
            save('snapshot.json', self.snapshot)
            if self.disk_cache:
                save('disk-cache.json', self.disk_cache)
        self.view_cache = None
        self.response_cache = None
        self.structure_cache = None
        self.media_view_cache = None
        self.view_revision = ""
        self.media_cache = read("media_cache.json", {})
        self.media_overrides = read("media_overrides.json", {})
        self.filter_presets = read('filter-presets.json', {})
        self.site_profiles = read('site-profiles.json', {})
        self.site_directory = read('site-directory.json', {'revision': '', 'sites': []})
        self.site_accounts = read('site-accounts.json', {'accounts': {}, 'checkins': {}})
        self.profile_group_settings = read('profile-groups.json', {})
        self.release_mappings = read('release-groups.json', {})
        self.directory_ledger = read('directory-ledger.json', {})
        updated = directory_ledger.record(self.directory_ledger, self.snapshot, self.connection)
        if updated != self.directory_ledger:
            save('directory-ledger.json', updated)
            self.directory_ledger = updated
        self.connection_status = ConnectionStatus()
        self.capacity = read('storage.json', {})
        self.capacity_lock = threading.Lock()
        self.disk_tree_cache = None
        self.disk_tree_lock = threading.Lock()
        self.diagnostic_report = None
        self.transfer_previews = {}
        self.updates = UpdateManager(DATA)
        raw_notifications = read('notifications.json', {})
        self.notifications = NotificationSettings(**(raw_notifications if isinstance(raw_notifications, dict) else {}))
        if saved_passwords.get('bark_url'):
            self.notifications.bark_url = saved_passwords['bark_url']
        self.notifier = Notifier()
        raw_transfer_ledger = read('transfer-ledger.json', {})
        self.transfer_ledger = raw_transfer_ledger if isinstance(raw_transfer_ledger, dict) else {}
        self.transfer_report = read('transfer-last-report.json', None)
        raw_transfer_history = read('transfer-history.json', [])
        self.transfer_history = raw_transfer_history if isinstance(raw_transfer_history, list) else []
        if not self.transfer_history and isinstance(self.transfer_report, dict):
            self.transfer_history = [{
                'id': f"tr-{int(self.transfer_report.get('started_at', 0))}",
                'source_id': self.transfer_report.get('source_id'),
                'target_id': self.transfer_report.get('target_id'),
                'switch_mode': self.transfer_report.get('switch_mode'),
                'started_at': self.transfer_report.get('started_at'),
                'finished_at': self.transfer_report.get('finished_at'),
                'cancelled': bool(self.transfer_report.get('cancelled')),
                'summary': self.transfer_report.get('summary') or {},
                'items': (self.transfer_report.get('items') or [])[:100],
            }]
        self.transfer_cancel = None
        self.job_cancel = None


state = State()
from contextlib import asynccontextmanager

_client_hub = None


@asynccontextmanager
async def _lifespan(_app):
    yield
    if _client_hub is not None:
        _client_hub.close()


app = FastAPI(title="SeedHarbor · 泊种", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)


@app.middleware('http')
async def _log_api_activity(request: Request, call_next):
    path = request.url.path
    if not path.startswith('/api/') or path == '/api/logs':
        return await call_next(request)
    t0 = time.perf_counter()
    try:
        resp = await call_next(request)
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000
        record_event('ERROR', 'api', f'{request.method} {path} -> EXCEPTION ({ms:.0f}ms): {exc}')
        raise
    ms = (time.perf_counter() - t0) * 1000
    status = resp.status_code
    if status >= 500:
        record_event('ERROR', 'api', f'{request.method} {path} -> HTTP {status} ({ms:.0f}ms)')
    elif status >= 400:
        record_event('WARNING', 'api', f'{request.method} {path} -> HTTP {status} ({ms:.0f}ms)')
    elif request.method != 'GET' or ms >= 250.0:
        record_event('INFO', 'api', f'{request.method} {path} -> HTTP {status} ({ms:.0f}ms)')
    return resp
access = Access(data_dir=DATA)
access.install(app, STATIC, lambda: state.token)


@app.exception_handler(ValueError)
async def value_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic's input/context may contain the ENTIRE connection request.
    # Avoid reflecting even custom validator messages which can quote input.
    messages = {'missing': '此项必填', 'greater_than_equal': '数值低于允许范围',
                'less_than_equal': '数值超过允许范围', 'too_long': '一次提交的条目数量超出上限',
                'url_parsing': '地址格式不正确',
                'int_parsing': '请输入整数', 'float_parsing': '请输入数字',
                'bool_parsing': '请选择启用或停用', 'string_type': '请输入文本'}
    errors = []
    for error in exc.errors():
        # Dict keys are also user input. Only expose schema field names/indices.
        loc = [part for part in error.get('loc', ()) if isinstance(part, int) or part in ALLOWED_ERROR_FIELDS]
        message = messages.get(error['type'], '参数格式或组合不正确，请检查设置')
        errors.append({'loc': loc, 'msg': message})
    return JSONResponse({'detail': errors}, status_code=422)


class JobCancelled(Exception):
    """Raised at safe progress checkpoints when the user cancels a running job."""


def settings_writable_required():
    if state.shutting_down:
        raise HTTPException(409, '应用正在启动更新或退出，请稍后操作')
    if (DATA / 'settings-import.pending.json').exists():
        raise HTTPException(409, '配置导入写入尚未完成，请重启服务恢复后继续操作。')


def idle_required():
    if state.shutting_down:
        raise HTTPException(409, '应用正在退出，请重新打开后操作')
    settings_writable_required()
    if state.job and state.job["status"] == "running":
        raise HTTPException(409, "当前扫描或执行尚未结束")


def start_job(title, work, *, kind=None):
    with state.lock:
        idle_required()
        cancel_event = state.transfer_cancel if kind == 'transfer' and state.transfer_cancel else threading.Event()
        state.job_cancel = cancel_event
        job = {"id": uuid.uuid4().hex, "status": "running", "title": title,
               "done": 0, "total": 0, "message": title, "started": time.time(),
               "cancelling": False}
        if kind:
            job['kind'] = kind
        state.job = job
    cancel_raised = False
    def progress(done, total, message):
        nonlocal cancel_raised
        if cancel_event.is_set() and not cancel_raised and kind != 'transfer':
            cancel_raised = True
            raise JobCancelled('用户已中断当前任务（已完成部分已保留）')
        with state.lock:
            job.update(done=done, total=total, message=message)
    def run():
        try:
            result_id = work(progress)
            with state.lock:
                if kind not in ('verify', 'update'):
                    state.view_cache = None
                was_cancelled = (result_id.get('cancelled', False)
                                 if kind == 'transfer' and isinstance(result_id, dict)
                                 else cancel_event.is_set())
                job['cancelling'] = False
                job.update(
                    status="cancelled" if was_cancelled else "done",
                    message="任务已中断（已完成部分已保留）" if was_cancelled else "完成",
                    finished=time.time(),
                )
                if isinstance(result_id, str):
                    job['result_id'] = result_id
            if not cancel_event.is_set() and kind in ('refresh', 'disk', 'details'):
                state.notifier.dispatch(
                    state.notifications, 'scan',
                    title=f'SeedHarbor {title}完成',
                    body=f'{title}已顺利完成。',
                    is_error=False,
                )
        except JobCancelled as exc:
            with state.lock:
                if kind not in ('verify', 'update'):
                    state.view_cache = None
                job.update(status="cancelled", cancelling=False, message=str(exc) or "任务已中断（已完成部分已保留）", finished=time.time())
        except Exception as exc:
            with state.lock:
                # Network exceptions may include request URLs. Never return raw credentials/URLs.
                message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else f"{type(exc).__name__}：操作未完成，请检查连接、权限或稍后重试"
                job.update(status="error", cancelling=False, message=message, finished=time.time())
            state.notifier.dispatch(
                state.notifications, 'error',
                title=f'SeedHarbor 任务出错：{title}',
                body=message,
                is_error=True,
            )
        finally:
            with state.lock:
                if state.job_cancel is cancel_event:
                    state.job_cancel = None
    threading.Thread(target=run, daemon=True).start()
    return job


def store_snapshot(snapshot):
    if snapshot.get('disk'):
        disk = snapshot['disk']
        disk.setdefault('roots', root_paths(snapshot, state.policy))
        disk.setdefault('excludes', scan_excludes(snapshot, state.policy))
    if unresolved_reports():
        snapshot = {**snapshot, 'needs_refresh': True,
                    'refresh_reason': '上次清理有结果待核实，请打开历史记录并核对结果；同步下载器不能替代文件结果核对。'}
    save("snapshot.json", snapshot)
    with state.lock:
        ledger = directory_ledger.record(state.directory_ledger, snapshot, state.connection)
        if ledger != state.directory_ledger:
            save('directory-ledger.json', ledger)
            state.directory_ledger = ledger
        if snapshot.get('disk') and snapshot['disk'] is not state.disk_cache:
            save('disk-cache.json', snapshot['disk'])
            state.disk_cache = snapshot['disk']
        state.snapshot = snapshot
        state.view_cache = None
        state.plans.clear()


def store_cleanup(report):
    retained, disk = cleaned_snapshots(state.snapshot, state.disk_cache, report)
    if disk and not (retained or {}).get('disk'):
        save('disk-cache.json', disk)
        state.disk_cache = disk
    if retained is not None:
        store_snapshot(retained)


def record_observations(snapshot):
    existing = state.observations
    live_hashes = {t["hash"] for t in snapshot["torrents"]}
    existing = {k: v for k, v in existing.items() if k.split("|", 1)[0] in live_hashes}
    for h, trackers in snapshot.get("details", {}).items():
        now = snapshot.get('tracker_checked_at', {}).get(h, snapshot.get('captured_at', time.time()))
        # Aggregate repeated addresses from the same host into one observation.
        hosts = {}
        for t in trackers:
            hosts.setdefault(t["host"], []).append(t)
        for host, rows in hosts.items():
            key = h + "|" + host
            if rows and all(t["status"] == 4 for t in rows):
                prev = existing.get(key, {"first": now, "last": 0, "count": 0})
                if now - prev["last"] >= 60:
                    prev.update(last=now, count=prev["count"] + 1)
                existing[key] = prev
            else:
                existing.pop(key, None)
    state.observations = existing
    save("observations.json", existing)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/api/bootstrap")
def bootstrap():
    return {"token": state.token, "connection": state.connection.public(), "policy": state.policy.model_dump(),
            "has_snapshot": bool(state.snapshot), "access": {"mode": access.mode}, "updates": state.updates.public(),
            "catalog": catalog_sync.catalog_status(DATA),
            "notifications": state.notifications.public()}


def apply_label_matches(snapshot):
    inferred = infer_host_aliases(snapshot, state.policy.aliases, resolve_site)
    if not inferred:
        return {}
    updated = state.policy.model_copy(deep=True)
    updated.aliases.update(inferred)
    updated = migrate_policy(updated, snapshot, state.policy)
    state.policy = updated
    save('policy.json', updated.model_dump())
    state.view_cache = state.structure_cache = state.response_cache = None
    state.view_revision = uuid.uuid4().hex
    return inferred


def capacity_scope():
    return [connection_scope(state.connection), root_paths(state.snapshot or {'torrents': []}, state.policy)]


@app.get('/api/storage')
def storage():
    with state.lock:
        scope = capacity_scope()
        cached = state.capacity
        if cached.get('scope', [None])[0] != scope[0]:
            return {'volumes': [], 'errors': [], 'stale': True, 'current_scope': scope}
        return {**cached, 'stale': cached.get('scope') != scope, 'current_scope': scope}


@app.get('/api/disk/tree')
def disk_tree(path: str = '', query: str = Query('', max_length=200), offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200)):
    with state.lock:
        view = data()
        rows = (view or {}).get('disk_files')
        key = (id(rows), bool((view or {}).get('files_complete')), tuple((view or {}).get('roots', [])))
    # Build once from the immutable cached view, without blocking status or settings.
    with state.disk_tree_lock:
        cached = state.disk_tree_cache
        if cached is None or cached[0] != key:
            cached = (key, rows, DiskTree(view))
            with state.lock:
                if state.view_cache is view:
                    state.disk_tree_cache = cached
    return cached[2].browse(path, query, offset, limit)


@app.get('/api/settings/export')
def export_preferences(include_directories: bool = False):
    with state.lock:
        result = settings_transfer.export_settings(state)
        if not include_directories:
            result['sections'].pop('directories')
        return result


async def transfer_body(request):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 2 * 1024 * 1024:
            raise HTTPException(413, '配置文件不能超过 2 MiB。')
    try:
        value = json.loads(body)
    except ValueError:
        raise ValueError('请选择有效的 JSON 配置文件。') from None
    if not isinstance(value, dict):
        raise ValueError('配置内容必须是对象。')
    return value


@app.post('/api/settings/import/preview')
async def preview_preferences(request: Request):
    value = await transfer_body(request)
    with state.lock:
        idle_required()
        require_reconciled()
        files, changes = settings_transfer.prepare(state, value.get('bundle'), value.get('sections', []))
        candidate = Policy(**files['policy.json'])
        if candidate.aliases != state.policy.aliases:
            candidate = migrate_policy(candidate, state.snapshot, state.policy)
            files['policy.json'] = candidate.model_dump()
            for change in changes:
                if change['section'] == 'stations':
                    change['after'] = {k: files['policy.json'][k] for k in change['after']}
        root_paths(state.snapshot or {'torrents': []}, candidate)
        current = settings_transfer.export_settings(state)
        ident = uuid.uuid4().hex
        state.transfer_previews = {k:v for k,v in state.transfer_previews.items() if v['expires'] > time.time()}
        if len(state.transfer_previews) >= 5:
            state.transfer_previews.pop(next(iter(state.transfer_previews)))
        state.transfer_previews[ident] = {'files': files, 'expires': time.time()+900,
                                        'baseline': settings_transfer.digest(current)}
        return {'id': ident, 'changes': changes, 'expires_in': 900,
                'directories_included': 'directories' in value.get('sections', [])}


@app.post('/api/settings/import/apply')
async def apply_preferences(request: Request):
    value = await transfer_body(request)
    with state.lock:
        idle_required()
        require_reconciled()
        ident = value.get('id')
        preview = state.transfer_previews.get(ident) if isinstance(ident, str) else None
        if value.get('confirmation') != '确认导入' or not preview or preview['expires'] <= time.time():
            raise ValueError('请重新预览配置差异，再确认导入。')
        if preview['baseline'] != settings_transfer.digest(settings_transfer.export_settings(state)):
            raise HTTPException(409, '设置在预览后发生变化，请重新预览。')
        files = preview['files']
        old = state.policy
        candidate = Policy(**files['policy.json'])
        paths_changed = any(getattr(old, k) != getattr(candidate, k) for k in ('scan_roots', 'extra_roots', 'exclude_paths', 'path_maps'))
        # Journal ensures a process interruption cannot leave a permanent partial import.
        save('settings-import.pending.json', files, durable=True)
        for name, content in files.items():
            save(name, content, durable=True)
        state.policy = candidate
        state.site_profiles = files['site-profiles.json']
        state.profile_group_settings = files['profile-groups.json']
        state.release_mappings = files['release-groups.json']
        state.filter_presets = files['filter-presets.json']
        if paths_changed and state.snapshot:
            state.snapshot = scoped_snapshot(state.snapshot, candidate, state.disk_cache)
            save('snapshot.json', state.snapshot)
        (DATA / 'settings-import.pending.json').unlink(missing_ok=True)
        state.plans.clear()
        state.transfer_previews.clear()
        state.view_cache = state.structure_cache = state.media_view_cache = state.disk_tree_cache = None
        return {'ok': True, 'paths_changed': paths_changed,
                'message': '配置已导入；目录变化将在你点击“补充统计”后读取。' if paths_changed else '配置已导入。'}


@app.post('/api/storage')
def refresh_storage():
    with state.lock:
        idle_required()
        scope = capacity_scope()
        connection = state.connection.model_copy(deep=True)
    if not scope[1]:
        return {'volumes': [], 'errors': [], 'stale': False, 'current_scope': scope,
                'message': '同步下载器或添加扫描目录后可读取容量'}
    if not state.capacity_lock.acquire(blocking=False):
        raise HTTPException(409, '磁盘容量正在读取')
    try:
        with nas_client(connection) as nas:
            value = nas.run({'op': 'capacity', 'paths': scope[1]}, timeout=30)
        with state.lock:
            if capacity_scope() != scope:
                raise ValueError('读取期间连接或目录已变化，请重试')
            state.capacity = {**value, 'scope': scope}
            save('storage.json', state.capacity)
            return {**state.capacity, 'stale': False, 'current_scope': scope}
    except HTTPException:
        raise
    except Exception as exc:
        message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__
        raise HTTPException(400, '磁盘容量读取失败，请检查 SSH 连接及目录：' + message) from None
    finally:
        state.capacity_lock.release()


@app.get('/api/site-manager')
def site_manager():
    with state.lock:
        return {**state.site_directory, 'catalog': catalog_entries()}


@app.post('/api/site-manager')
def save_site_directory(value: SiteDirectory):
    with state.lock:
        settings_writable_required()
        if value.revision != state.site_directory['revision']:
            raise HTTPException(409, '站点清单已在其他窗口更新，请刷新清单后重试')
        updated = updated_directory(value, state.site_directory, (data() or {}).get('sites', []))
        save('site-directory.json', updated)
        state.site_directory = updated
        return updated


@app.get('/api/site-profiles')
def site_profiles():
    view = data()
    return {'groups': profile_groups(state.profile_group_settings), 'description': PROFILE_CATALOG['description'],
            'directory': state.site_directory,
            'checked_at': PROFILE_CATALOG['checked_at'], 'sources': PROFILE_CATALOG['sources'],
            'profiles': {s['id']: profile_for(s, state.site_profiles, state.profile_group_settings) for s in (view or {}).get('sites', [])},
            'references': {s['id']: profile_for(s, {}) for s in (view or {}).get('sites', [])},
            'used_groups': sorted({v['group'] for v in state.site_profiles.values()})}


@app.post('/api/site-profiles')
def site_profile_update(value: SiteProfileUpdate):
    with state.lock:
        settings_writable_required()
        if value.group != 'auto' and value.group not in {g['id'] for g in profile_groups(state.profile_group_settings)}:
            raise HTTPException(400, '分级不存在，请刷新分级列表')
        view = data()
        site = next((s for s in (view or {}).get('sites', []) if s['id'] == value.site_id), None)
        if not site:
            raise HTTPException(404, '站点不存在，请刷新后重试')
        updated = dict(state.site_profiles)
        keys = [site['id'], *['host:'+h for h in site.get('hosts', [])]]
        for key in keys:
            if value.group == 'auto':
                updated.pop(key, None)
            else:
                updated[key] = {'group': value.group, 'note': value.note, 'updated_at': time.time()}
        save('site-profiles.json', updated)
        state.site_profiles = updated
    return site_profiles()


@app.post('/api/profile-groups')
def profile_groups_update(value: ProfileGroupsUpdate):
    with state.lock:
        settings_writable_required()
        groups = [g.model_dump() for g in value.groups]
        ids = [g['id'] for g in groups]
        if len(set(ids)) != len(ids) or not set(PROFILE_GROUPS).issubset(ids):
            raise HTTPException(400, '内置分级必须保留，分级 ID 不可重复')
        if len({g['label'].casefold() for g in groups}) != len(groups):
            raise HTTPException(400, '分级名称不能重复')
        for group in groups:
            if group['id'] in PROFILE_GROUPS:
                if group != PROFILE_GROUPS[group['id']]:
                    raise HTTPException(400, '内置分级仅支持调整顺序')
            elif not group['id'].startswith('custom:'):
                raise HTTPException(400, '自定义分级 ID 必须以 custom: 开头')
        used = {p['group'] for p in state.site_profiles.values()}
        if used.difference(ids):
            raise HTTPException(409, '该分级仍被站点使用，请先修改这些站点的分级')
        settings = {'custom': [g for g in groups if g['id'] not in PROFILE_GROUPS], 'order': ids}
        save('profile-groups.json', settings)
        state.profile_group_settings = settings
    return site_profiles()


@app.post("/api/policy")
def policy(value: Policy, scan_scope: bool = False):
    with state.lock:
        idle_required()
        for key in ('scan_roots', 'extra_roots', 'exclude_paths'):
            paths = getattr(value, key)
            if paths is not None:
                setattr(value, key, sorted({norm(p.strip()) for p in paths if p.strip()}))
        value.path_maps = [{'from': norm(m.get('from', '').strip()), 'to': norm(m.get('to', '').strip())} for m in value.path_maps]
        root_paths(state.snapshot or {'torrents': []}, value)
        value = migrate_policy(value, state.snapshot, state.policy)
        paths_changed = (state.policy.scan_roots, state.policy.extra_roots, state.policy.exclude_paths, state.policy.path_maps) != (value.scan_roots, value.extra_roots, value.exclude_paths, value.path_maps)
        cached_disk = state.disk_cache or (state.snapshot or {}).get('disk')
        if cached_disk and 'roots' not in cached_disk:
            cached_disk = {**cached_disk, 'roots': root_paths(state.snapshot, state.policy),
                           'excludes': scan_excludes(state.snapshot, state.policy)}
            state.disk_cache = cached_disk
        state.policy = value
        state.view_cache = None
        state.plans.clear()
        if state.snapshot and paths_changed:
            state.snapshot = scoped_snapshot(state.snapshot, value, cached_disk)
            state.structure_cache = None
            save("snapshot.json", state.snapshot)
        save("policy.json", value.model_dump())
        job, warning = None, ''
        if state.snapshot and state.snapshot.get('disk_scope_pending') and (paths_changed or scan_scope):
            if state.connection.ssh_host:
                job = start_job('统计新增扫描范围', sync_scope, kind='scope')
            else:
                warning = '扫描范围已保存；请连接 NAS 后补充统计新增目录。'
    return {"ok": True, "policy": value.model_dump(), "paths_changed": paths_changed,
            "scope_job": job, "scope_warning": warning}


@app.get('/api/scope')
def scope():
    with state.lock:
        snapshot = state.snapshot or {'torrents': []}
        return {'roots': root_paths(snapshot, state.policy), 'discovered': discovered_roots(snapshot, state.policy),
                'history': directory_ledger.view(state.directory_ledger, state.snapshot, state.connection, state.policy)}


@app.delete('/api/scope/history/{ident}')
def forget_directory(ident: str):
    with state.lock:
        idle_required()
        updated = directory_ledger.forget(state.directory_ledger, ident, state.snapshot, state.connection, state.policy)
        save('directory-ledger.json', updated)
        state.directory_ledger = updated
    return {'ok': True}


@app.get("/api/job")
def job():
    return state.job


@app.post("/api/job/cancel")
def cancel_job():
    with state.lock:
        if not state.job or state.job.get('status') != 'running' or not state.job_cancel:
            raise HTTPException(409, '当前没有正在运行的后台任务')
        state.job_cancel.set()
        if state.transfer_cancel:
            state.transfer_cancel.set()
        state.job['cancelling'] = True
        state.job['message'] = '正在安全中断，等待当前步骤完成…'
        return {'ok': True, 'message': '已请求中断，当前步骤结束后将停止'}


@app.post('/api/resource-sites')
def resource_sites(value: ResourceSites):
    with state.lock:
        idle_required()
        state.policy.resource_keep_sites = sorted(set(value.sites))
        save('policy.json', state.policy.model_dump())
        state.plans.clear()
    return {'sites': state.policy.resource_keep_sites}


@app.get('/api/filter-presets')
def filter_presets():
    with state.lock:
        return {'presets': sorted(state.filter_presets.values(), key=lambda p: p['updated_at'], reverse=True)}


@app.post('/api/filter-presets')
def save_filter_preset(value: FilterPreset):
    with state.lock:
        settings_writable_required()
        if value.id and value.id not in state.filter_presets:
            raise HTTPException(404, '方案已不存在，请另存为新方案')
        if not value.id and len(state.filter_presets) >= 100:
            raise ValueError('最多保存 100 个筛选方案，请先删除不再使用的方案')
        ident = value.id or uuid.uuid4().hex
        item = {**value.model_dump(), 'id': ident, 'updated_at': time.time()}
        updated = {**state.filter_presets, ident: item}
        save('filter-presets.json', updated)
        state.filter_presets = updated
        return item


@app.delete('/api/filter-presets/{ident}')
def delete_filter_preset(ident: str):
    with state.lock:
        settings_writable_required()
        if ident not in state.filter_presets:
            raise HTTPException(404, '方案已不存在')
        updated = {key: value for key, value in state.filter_presets.items() if key != ident}
        save('filter-presets.json', updated)
        state.filter_presets = updated
    return {'ok': True}


@app.post('/api/release-groups')
def update_release_group(value: ReleaseGroupMapping):
    with state.lock:
        settings_writable_required()
        view = data()
        key = value.group.casefold()
        if not any(g['group'].casefold() == key for t in (view or {}).get('tasks', []) for g in t['release']['groups']):
            raise HTTPException(404, '当前文件名未识别到这个发布组，请刷新后重试')
        if value.site_id and value.site_id not in BY_ID:
            raise HTTPException(400, '请选择站点目录中的站点')
        updated = dict(state.release_mappings)
        if value.reset:
            updated.pop(key, None)
        else:
            updated[key] = value.site_id
        save('release-groups.json', updated)
        state.release_mappings = updated
        state.view_cache = None
        state.view_revision = uuid.uuid4().hex
    return {'ok': True}


@app.post('/api/bonus/rules')
def update_bonus_rule(value: BonusRuleUpdate):
    with state.lock:
        idle_required()
        if value.reset:
            state.bonus_rules.pop(value.site_id, None)
        else:
            cleaned = bonus_engine.sanitize_rule_override(value.rule)
            if cleaned:
                state.bonus_rules[value.site_id] = cleaned
            else:
                state.bonus_rules.pop(value.site_id, None)
        save('bonus-rules.json', state.bonus_rules)
        state.view_cache = None
        state.view_revision = uuid.uuid4().hex
        return {'ok': True, 'rule': bonus_engine.rule_for_site(value.site_id, state.bonus_rules)}


def data():
    with state.lock:
        if not state.snapshot:
            return None
        if state.view_cache is None:
            scope = (None if state.policy.scan_roots is None else tuple(state.policy.scan_roots), tuple(state.policy.extra_roots), tuple(state.policy.exclude_paths),
                     tuple((m.get("from"), m.get("to")) for m in state.policy.path_maps))
            cached = state.structure_cache
            if cached is None or cached[0] is not state.snapshot or cached[1] != scope:
                cached = (state.snapshot, scope, prepare_structure(state.snapshot, state.policy))
                state.structure_cache = cached
                state.media_view_cache = None
                state.view_revision = uuid.uuid4().hex
            view = analyze(state.snapshot, state.policy, state.observations, structure=cached[2], release_mappings=state.release_mappings, bonus_rules=state.bonus_rules)
            if state.media_view_cache is None:
                annotate(view, state.media_cache, state.media_overrides)
                state.view_revision = uuid.uuid4().hex
                state.media_view_cache = ({t["hash"]: t.get("media") for t in view["tasks"]},
                                          {f["path"]: f.get("media") for f in view["disk_files"]}, view["media_summary"])
            else:
                tasks, files, summary = state.media_view_cache
                for row in view["tasks"]:
                    row["media"] = tasks.get(row["hash"])
                for row in view["disk_files"]:
                    row["media"] = files.get(row["path"])
                view["media_summary"] = summary
            state.view_cache = view
        return state.view_cache


def _view_disk_fingerprint():
    snap = state.snapshot
    if not snap:
        return ''
    h = hashlib.sha256()
    h.update(b'view-cache-v1;')
    for k in ('captured_at', 'qb_synced_at', 'disk_scanned_at', 'disk_scope_updated_at', 'files_complete', 'disk_scanned', 'needs_refresh', 'refresh_reason'):
        h.update(f'{k}={snap.get(k)!r};'.encode('utf-8'))
    h.update(f"n={len(snap.get('tasks') or ())}:{len(snap.get('disk_files') or ())};".encode('utf-8'))
    h.update(state.policy.model_dump_json().encode('utf-8'))
    h.update(json.dumps(state.observations, sort_keys=True, ensure_ascii=False).encode('utf-8'))
    h.update(json.dumps(state.release_mappings, sort_keys=True, ensure_ascii=False).encode('utf-8'))
    h.update(json.dumps(state.bonus_rules, sort_keys=True, ensure_ascii=False).encode('utf-8'))
    h.update(json.dumps(state.media_overrides, sort_keys=True, ensure_ascii=False).encode('utf-8'))
    for fname in ('snapshot.json', 'media-cache.json'):
        p = data_directory() / fname
        if p.is_file():
            try:
                st = p.stat()
                h.update(f'{fname}:{st.st_mtime_ns}:{st.st_size}'.encode('utf-8'))
            except OSError:
                pass
    return h.hexdigest()


def _try_load_disk_view_cache(fp: str):
    if not fp:
        return None
    meta_path = data_directory() / 'view-cache.meta.json'
    gz_path = data_directory() / 'view-cache.json.gz'
    if not (meta_path.is_file() and gz_path.is_file()):
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        if meta.get('fingerprint') != fp:
            return None
        return meta.get('etag_token') or uuid.uuid4().hex, gz_path.read_bytes()
    except (OSError, ValueError):
        return None


def _save_disk_view_cache(fp: str, etag_token: str, gz_bytes: bytes):
    if not fp or not gz_bytes:
        return
    try:
        d = data_directory()
        gz_tmp = d / 'view-cache.json.gz.tmp'
        gz_tmp.write_bytes(gz_bytes)
        gz_tmp.replace(d / 'view-cache.json.gz')
        meta_tmp = d / 'view-cache.meta.json.tmp'
        meta_tmp.write_text(json.dumps({'fingerprint': fp, 'etag_token': etag_token}), encoding='utf-8')
        meta_tmp.replace(d / 'view-cache.meta.json')
    except OSError:
        pass


@app.get("/api/data")
def data_response(scope: str = "full", revision: str = "", request: Request = None):
    with state.lock:
        if not state.snapshot:
            return Response(content=b'null', media_type='application/json')
        compressed = bool(request and accepts_gzip(request.headers.get('accept-encoding', '')))
        if state.view_cache is None and scope != 'policy':
            fp = _view_disk_fingerprint()
            disk_hit = _try_load_disk_view_cache(fp)
            if disk_hit is not None:
                etag_tok, gz_bytes = disk_hit
                rep = 'full-gzip' if compressed else 'full'
                headers = {'ETag': '"' + etag_tok + '-' + rep + '"', 'Vary': 'Accept-Encoding'}
                etag = headers['ETag']
                if request and any(t.strip().removeprefix('W/') in (etag, '*')
                                   for t in request.headers.get('if-none-match', '').split(',')):
                    return Response(status_code=304, headers=headers)
                if compressed:
                    headers['Content-Encoding'] = 'gzip'
                    return Response(content=gz_bytes, media_type='application/json', headers=headers)
                return Response(content=gzip.decompress(gz_bytes), media_type='application/json', headers=headers)
        view = data()
        current = state.view_revision
        cached = state.response_cache
        if cached is None or cached[0] is not view or cached[1] != current:
            cached = (view, current, uuid.uuid4().hex, {})
            state.response_cache = cached
        partial = bool(view and scope == 'policy' and revision == current)
        variant = 'policy' if partial else 'full'
        representation = variant + ('-gzip' if compressed else '')
        headers = {'ETag': '"' + cached[2] + '-' + representation + '"', 'Vary': 'Accept-Encoding'}
        etag = headers['ETag']
        if request and any(t.strip().removeprefix('W/') in (etag, '*')
                           for t in request.headers.get('if-none-match', '').split(',')):
            return Response(status_code=304, headers=headers)
        if variant not in cached[3]:
            if partial:
                fields = ("hash", "sites", "shared", "protected", "eligible", "resource_eligible", "selectable", "protection", "groups", "reasons", "anomalies", "age_days", "cross_group")
                payload = {"partial": True, "revision": current, "sites": view["sites"],
                           "site_catalog": view["site_catalog"], "summary": view["summary"],
                           "cross_seed": view["cross_seed"], "cache": view['cache'],
                           "task_updates": [{k: t[k] for k in fields} for t in view["tasks"]]}
            else:
                payload = {**view, "revision": current} if view else None
            cached[3][variant] = JSONResponse(payload).body
        if compressed:
            if representation not in cached[3]:
                cached[3][representation] = gzip.compress(cached[3][variant], compresslevel=1, mtime=0)
                if variant == 'full':
                    _save_disk_view_cache(_view_disk_fingerprint(), cached[2], cached[3][representation])
            headers['Content-Encoding'] = 'gzip'
        return Response(content=cached[3][representation], media_type='application/json', headers=headers)


def accepts_gzip(value):
    encodings = {}
    for part in value.lower().split(','):
        name, *params = part.strip().split(';')
        quality = 1.0
        for param in params:
            key, sep, val = param.strip().partition('=')
            if key == 'q' and sep:
                try:
                    quality = float(val)
                except ValueError:
                    quality = 0
        encodings[name] = quality
    return 0 < encodings.get('gzip', encodings.get('*', 0)) <= 1


def media_index():
    view = data()
    if not view:
        raise ValueError("请先读取任务或扫描磁盘")
    return {row["media"]["key"]: row["media"] for row in [*view["tasks"], *view["disk_files"]] if row.get("media")}


@app.post("/api/media/search")
def media_search(value: MediaSearch):
    with state.lock:
        idle_required()
        if value.key not in media_index():
            raise ValueError("资源已变化，请重新读取列表")
    query = safe_query(value.query)
    lookup = TitleLookup()
    try:
        candidates = lookup.search(query, value.year)
    except httpx.HTTPError:
        raise ValueError("在线资料查询失败，请稍后重试；也可手动填写中文名") from None
    finally:
        lookup.close()
    with state.lock:
        state.media_cache[value.key] = {"query": query, "year": value.year, "candidates": candidates, "checked_at": time.time()}
        save("media_cache.json", state.media_cache)
        state.view_cache = None
        state.media_view_cache = None
    return {"candidates": candidates}


@app.post("/api/media/confirm")
def media_confirm(value: MediaConfirm):
    with state.lock:
        idle_required()
        if value.key not in media_index():
            raise ValueError("资源已变化，请重新读取列表")
        if value.title.strip():
            state.media_overrides[value.key] = {"title": value.title.strip()}
        else:
            state.media_overrides.pop(value.key, None)
        save("media_overrides.json", state.media_overrides)
        state.view_cache = None
        state.media_view_cache = None
    return {"ok": True}


@app.post("/api/media/batch")
def media_batch(value: MediaBatch):
    index = media_index()
    keys = list(dict.fromkeys(value.keys))
    if any(k not in index for k in keys):
        raise ValueError("资源已变化，请重新读取列表")
    pending = [index[k] for k in keys if not index[k]["title"] and k not in state.media_cache][:25]
    if not pending:
        return {"status": "nothing", "message": "这些资源已有中文线索或已查询；可逐项重新搜索"}
    def work(progress):
        lookup = TitleLookup()
        try:
            for i, item in enumerate(pending):
                progress(i, len(pending), f"匹配影视中文名 {i + 1} / {len(pending)}")
                candidates = lookup.search(item["query"], item["year"])
                with state.lock:
                    state.media_cache[item["key"]] = {"query": item["query"], "year": item["year"], "candidates": candidates, "checked_at": time.time()}
                    save("media_cache.json", state.media_cache)
                    state.view_cache = None
                    state.media_view_cache = None
                if i < len(pending) - 1:
                    time.sleep(.3)
            progress(len(pending), len(pending), "中文名候选已更新")
        finally:
            lookup.close()
    return start_job("匹配影视中文名", work)


def downloader_client():
    if not state.connection.qb_enabled and not state.connection.transmission_enabled:
        if QBClient is not _DEFAULT_QB_CLIENT:
            return QBClient(state.connection)
        raise ValueError('请先添加至少一个下载器')
    if state.connection.qb_enabled and not state.connection.transmission_enabled:
        return QBClient(state.connection)
    return DownloaderFleet(state.connection, qb_factory=QBClient, transmission_factory=TransmissionClient)


def sync_scope(progress):
    snap = state.snapshot
    if not snap:
        raise ValueError('请先读取下载器任务，再统计扫描范围')
    roots, excludes = root_paths(snap, state.policy), scan_excludes(snap, state.policy)
    cached = state.disk_cache or snap.get('disk')
    requests = disk_scope.additions(cached, roots, excludes)
    results = []
    if requests:
        with nas_client(state.connection) as nas:
            for i, request in enumerate(requests):
                progress(i, len(requests), '保留原有统计，正在读取新增范围：' + '、'.join(request['roots']))
                results.append((request, nas.run({'op': 'scan', **request})))
    snap = {**snap, 'disk': disk_scope.extend(cached, roots, excludes, results), 'disk_scope_pending': []}
    store_snapshot(snap)
    errors = [e for _, result in results for e in result.get('errors', [])]
    if errors:
        raise ValueError('新增范围部分未读完，原有统计已保留。请在“磁盘残留”查看无法读取的目录，再核对 NAS 变化。')
    progress(len(requests), len(requests), '扫描范围统计已更新')


@app.post('/api/disk/scope')
def fill_disk_scope():
    if not state.snapshot:
        raise ValueError('请先读取下载器任务')
    return start_job('补充扫描范围统计', sync_scope, kind='scope')


def sync_qb(progress, include_details=False, force=False):
    previous = state.snapshot
    progress(0, 0, "读取任务概况，与本地缓存比较变化")
    qb = downloader_client()
    try:
        snap = merge_snapshot(qb.overview(), previous)
        snap['sources'] = source_manifest(state.connection)
        cached_disk = snap.get('disk') or state.disk_cache
        snap = scoped_snapshot(snap, state.policy, cached_disk)
        if snap.get('disk') and 'scanned_at' not in snap['disk']:
            snap['disk'] = {**snap['disk'], 'scanned_at': (previous or {}).get('captured_at', 0)}
        if include_details or snap['details_initialized']:
            qb.details(snap, progress, force=force, checkpoint=store_snapshot)
            if (snap['sync_stats']['files_fetched'] or snap['sync_stats']['trackers_fetched'] or snap['detail_errors']) and task_fingerprint(qb.infos()) != task_fingerprint(snap['torrents']):
                snap['files_complete'] = False
                snap['needs_refresh'] = True
                snap['refresh_reason'] = '同步期间任务增减、文件信息或完成状态发生变化，请再次同步后继续审核。'
                snap['detail_errors']['changed'] = snap['refresh_reason']
            record_observations(snap)
        with state.lock:
            apply_label_matches(snap)
            migrated = migrate_policy(state.policy, snap)
            if migrated != state.policy:
                state.policy = migrated
                save('policy.json', migrated.model_dump())
            store_snapshot(snap)
        if cached_disk and snap.get('disk_scope_pending') and state.connection.ssh_enabled and state.connection.ssh_host:
            sync_scope(progress)
    finally:
        qb.close()


def _maybe_sync_disk_after_qb(progress):
    if (
        state.connection.ssh_enabled
        and state.connection.ssh_host
        and state.snapshot
        and state.snapshot.get('files_complete')
        and root_paths(state.snapshot, state.policy)
    ):
        sync_disk(lambda done, total, msg: progress(done, total, '核对 NAS · ' + msg), force=False)


@app.post("/api/refresh")
def refresh(include_disk: bool = False):
    def work(progress):
        sync_qb(progress)
        if include_disk:
            _maybe_sync_disk_after_qb(progress)
    return start_job('同步下载器与 NAS 变化' if include_disk else '同步下载器变化', work)


@app.post("/api/sync-labels")
def sync_labels():
    return start_job('同步下载器名称与标签', lambda progress: sync_qb(progress))


@app.get("/api/task/{torrent_hash}")
def task_detail(torrent_hash: str, offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=2000)):
    with state.lock:
        snapshot = state.snapshot
        task = next((t for t in (snapshot or {}).get('torrents', []) if t['hash'] == torrent_hash), None)
        if task is None:
            raise HTTPException(404, "任务已不在当前快照中，请更新列表")
        result = data()
        refs = state.structure_cache[2]['safety_refs']
        inventory = collections.defaultdict(set)
        # Expand only this task's declared files. The read-only detail view reuses
        # the same snapshot's reference index; deletion always builds fresh refs.
        file_refs({**snapshot, 'torrents': [task]}, state.policy, inventory)
        entries = sorted(inventory[torrent_hash])
        related = {h for path, _ in entries for h in refs.get(path, ())} - {torrent_hash}
        return {"files": [{"path": p, "size": size, "refs": sorted(refs.get(p, ()))}
                          for p, size in entries[offset:offset + limit]],
                "total": len(entries), "offset": offset,
                "related": [{"hash": t["hash"], "name": t["name"], "sites": t["sites"]}
                            for t in result["tasks"] if t["hash"] in related]}


@app.post("/api/details")
def details(force: bool = False, include_disk: bool = False):
    def work(progress):
        sync_qb(progress, include_details=True, force=force)
        if include_disk:
            _maybe_sync_disk_after_qb(progress)
    return start_job('完整重读下载器明细' if force else ('同步明细与 NAS 变化' if include_disk else '增量更新任务明细'), work)


def sync_disk(progress, force: bool = False):
    snap = dict(state.snapshot)
    previous = state.disk_cache
    known = {f['path']: stat_signature(f) for f in previous['files']} if previous and not force else None
    known_dirs = {d['path']: stat_signature(d) for d in previous.get('directories', [])} if previous and not force else None
    progress(0, 0, f"核对 NAS 文件元数据；复用 {len(known or {})} 条本地记录，仅传回变化项")
    with nas_client(state.connection) as nas:
        result = nas.run({"op": "scan", "roots": root_paths(snap, state.policy),
                          "excludes": scan_excludes(snap, state.policy), 'known': known, 'known_dirs': known_dirs})
    snap['disk'] = merge_disk(previous, result)
    snap['disk_scope_pending'] = []
    store_snapshot(snap)


@app.post("/api/disk")
def disk(force: bool = False):
    if not state.snapshot or not state.snapshot.get("files_complete"):
        raise HTTPException(400, "请先完成任务明细扫描")
    if not root_paths(state.snapshot, state.policy):
        raise ValueError('扫描范围为空，请在“目录与连接 → 扫描目录”添加目录')
    return start_job("完整重读 NAS 文件" if force else "增量核对 NAS 文件", lambda progress: sync_disk(progress, force=force))


@app.post("/api/plan")
def plan(selection: Selection):
    with state.lock:
        idle_required()
        if not state.snapshot:
            raise HTTPException(400, "请先读取任务")
        snapshot, policy, connection = state.snapshot, state.policy.model_copy(deep=True), state.connection
    return build_plan(snapshot, policy, connection, selection)


def build_plan(snapshot, policy, connection, selection, progress=None, background=False):
    require_reconciled()
    result = checked_plan(snapshot, policy, selection, connection, progress=progress)
    with state.lock:
        if not background:
            idle_required()
        if state.snapshot is not snapshot or state.policy != policy or state.connection is not connection:
            raise ValueError('核对期间任务、规则或连接发生变化，请重新生成审核清单')
        result["id"] = uuid.uuid4().hex
        result["task_fingerprint"] = task_fingerprint(snapshot["torrents"])
        result["reference_digest"] = refs_digest(snapshot, policy)
        now = time.time()
        state.plans = {k: v for k, v in state.plans.items() if now - v.get("created_at", 0) <= 3600}
        while len(state.plans) >= 10:
            state.plans.pop(next(iter(state.plans)))
        state.plans[result["id"]] = result
    return result


@app.post('/api/preview')
def preview(selection: Selection):
    with state.lock:
        idle_required()
        if not state.snapshot:
            raise HTTPException(400, '请先读取任务')
        snapshot, policy, connection = state.snapshot, state.policy.model_copy(deep=True), state.connection

        def work(progress):
            nonlocal snapshot, policy, connection, selection
            if selection.auto_sync:
                progress(0, 0, '清理前自动同步下载器与 NAS 变化…')
                sync_qb(lambda d, t, m: progress(d, t, '清理前同步 · ' + m))
                _maybe_sync_disk_after_qb(progress)
                with state.lock:
                    snapshot = state.snapshot
                    policy = state.policy.model_copy(deep=True)
                    connection = state.connection
                # Drop any selected hashes or orphan paths that already disappeared during pre-sync.
                cur_hashes = {t['hash'] for t in snapshot.get('torrents', [])}
                cur_disk = {f['path'] for f in (snapshot.get('disk') or {}).get('files', [])}
                kept_hashes = [h for h in selection.hashes if h in cur_hashes]
                kept_orphans = [p for p in selection.orphan_paths if (not cur_disk or p in cur_disk)]
                if not kept_hashes and not kept_orphans and not selection.resource_ids:
                    raise ValueError('自动同步后发现所选任务或残留文件已全部不存在，无需清理（页面数据已自动刷新）')
                selection = selection.model_copy(update={'hashes': kept_hashes, 'orphan_paths': kept_orphans})
            return build_plan(snapshot, policy, connection, selection, progress, background=True)['id']

        return start_job('同步并生成清理预览' if selection.auto_sync else '生成清理预览', work, kind='preview')


@app.get('/api/plan/{ident}')
def prepared_plan(ident: str):
    with state.lock:
        result = state.plans.get(ident)
        if not result:
            raise HTTPException(404, '清理预览已失效，请重新生成')
        return result


def checked_plan(snapshot, policy, selection, connection, progress=None):
    def resolve(paths):
        try:
            with nas_client(connection) as nas:
                return nas.run({'op': 'resolve_refs', 'paths': paths})['results']
        except (ValueError, RuntimeError):
            raise
        except Exception as exc:
            raise ValueError('无法通过 SSH 核对保留任务文件：' + type(exc).__name__
                             + '。请在“连接与目录”检查 SSH 认证及权限；尚未生成删除清单') from None
    def inspect(paths, roots, hard_excludes):
        with nas_client(connection) as nas:
            return nas.run({'op': 'inspect_files', 'paths': paths, 'roots': roots, 'hard_excludes': hard_excludes})
    return make_plan(snapshot, policy, selection, state.observations, reference_resolver=resolve, file_inspector=inspect,
                     progress=progress)


def refs_digest(snapshot, policy):
    refs, errors = file_refs(snapshot, policy)
    if errors:
        raise ValueError("文件引用清单不完整")
    return hashlib.sha256(json.dumps({p: sorted(h) for p, h in refs.items()}, sort_keys=True).encode()).hexdigest()


def cleanup_scope():
    return connection_scope(state.connection)


def unresolved_reports():
    reports = {}
    for path in DATA.glob('execution-*.json'):
        value = execution_history.load(path)
        if value and execution_history.valid_id(value.get('plan_id')):
            reports[value['plan_id']] = value
    if state.report and state.report.get('checkpoint_at', 0) >= reports.get(state.report['plan_id'], {}).get('checkpoint_at', 0):
        reports[state.report['plan_id']] = state.report
    return [r for r in reports.values() if operations.pending(r) or r.get('pending_metadata')]


def require_reconciled():
    if unresolved_reports():
        raise ValueError('上次清理有结果待核实，请先到历史记录核对结果；不会重复执行删除')


def checkpoint_report(report):
    report['checkpoint_at'] = time.time_ns()
    # Write the per-execution journal first so a crash cannot erase a pending batch.
    save('execution-' + report['plan_id'] + '.json', report, durable=True)
    state.report = report
    save('last_report.json', report, durable=True)


def reconcile_report(report):
    if report.get('scope') != cleanup_scope():
        raise ValueError('连接与原清理记录不一致，请恢复原下载器和 NAS 连接后核对结果')
    checkpoint = lambda: checkpoint_report(report)
    def tasks():
        client = downloader_client()
        try:
            return client.infos()
        finally:
            client.close()
    def paths(items):
        with nas_client(state.connection) as nas:
            return nas.run({'op': 'inspect_outcomes', 'paths': items})
    operations.reconcile(report, tasks, paths, checkpoint)
    # Unlink changes every surviving hardlink's ctime/nlink. Only stat peers of
    # the attempted inodes when the write response could not supply that metadata.
    pending = report.get('pending_metadata', [])
    if pending:
        try:
            rows = cleanup_results.path_observations(paths(pending)['results']).values()
            updates = report.setdefault('disk_updates', {})
            for row in rows:
                if row['path'] in pending and row.get('status') in ('present', 'missing'):
                    updates[row['path']] = row.get('file')
                    pending.remove(row['path'])
        except Exception:
            pass  # The persisted pending paths remain available for a read-only retry.
    report['reconciliation'] = {'status': 'pending' if operations.pending(report) or pending else 'done', 'checked_at': time.time()}
    checkpoint()


def refresh_report_space(report):
    before = report.get('space', {}).get('before', {})
    if not before.get('volumes'):
        return
    try:
        with nas_client(state.connection) as nas:
            report['space']['after'] = nas.run({'op': 'space', 'volumes': before['volumes']}, timeout=45)
        report['space'].pop('error', None)
    except Exception:
        report['space']['error'] = '无法读取清理后可用空间。文件删除结果已保留，可稍后只读核实。'


def verify_report(report, task_reader=None):
    def tasks():
        client = downloader_client()
        try:
            return client.infos()
        finally:
            client.close()
    def paths(items):
        with nas_client(state.connection) as nas:
            return nas.run({'op': 'inspect_outcomes', 'paths': items}, timeout=45)
    if any(report.get(k) for k in ('removed_tasks', 'deleted_files', 'removed_directories')):
        report['verification'] = cleanup_results.verification(report, task_reader or tasks, paths)
    refresh_report_space(report)


def execute_plan(plan, progress, confirm_protected=False, confirm_unmeasured=False):
    require_reconciled()
    if plan.get('overridden_tasks') and not confirm_protected:
        raise ValueError('本清单包含受保护任务，请额外确认本次解除保护后再执行')
    if plan.get('unmeasured_files') and not confirm_unmeasured:
        raise ValueError('本清单包含原未统计目录的文件，请二次确认后再执行')
    if plan.get("demo"):
        raise ValueError("示例数据禁止执行真实清理")
    if time.time() - plan["created_at"] > 3600:
        raise ValueError("清理预览已超过一小时，请重新生成")
    if hashlib.sha256(json.dumps(state.policy.model_dump(), sort_keys=True).encode()).hexdigest() != plan["policy_digest"]:
        raise ValueError("规则已变化，请重新生成预览")
    qb = downloader_client()
    report = {"started": time.time(), "plan_id": plan["id"], "removed_tasks": [], "deleted_files": [],
              "removed_directories": [], "kept_directories": [], "skipped": [], "status": "running",
              'scope': cleanup_scope(), 'operations': []}
    report['overridden_tasks'] = plan.get('overridden_tasks', [])
    report['unmeasured_files'] = plan.get('unmeasured_files', [])
    scope_options = {'approved_paths': plan.get('unmeasured_files', []),
                     'approved_directories': plan.get('unmeasured_directories', []),
                     'hard_excludes': plan.get('hard_excludes', [])}
    def checkpoint():
        checkpoint_report(report)
    save("plan-" + plan["id"] + ".json", plan)
    checkpoint()
    try:
        progress(0, 0, "对比所有已启用下载器的当前任务与已审核清单")
        fresh = qb.overview()
        if task_fingerprint(fresh["torrents"]) != plan["task_fingerprint"]:
            raise ValueError("任务增减、文件信息或完成状态自预览后发生变化，请同步下载器变化并重新审核；无需重新扫描整个 NAS")
        fresh['files'] = dict(state.snapshot.get('files', {}))
        fresh['disk'] = state.snapshot.get('disk')
        related = preflight_tasks(fresh, state.policy, plan)
        report['reference_check'] = {'current_tasks': len(fresh['torrents']), 'reread_tasks': len(related),
                                     'reused_tasks': len(fresh['torrents']) - len(related)}
        if related:
            progress(0, len(related), f'核对 {len(related)} 个可能引用待删文件的任务；复用其他任务清单')
            checked = qb.read_files(related, progress)
            if any(not checked.get(t['hash']) for t in related):
                raise ValueError('相关任务文件清单未完整读取，已停止执行')
            fresh['files'].update({t['hash']: checked[t['hash']] for t in related})
        fresh["files_complete"] = True
        if refs_digest(fresh, state.policy) != plan["reference_digest"]:
            raise ValueError("任务文件名或引用关系发生变化，请重新扫描并审核")
        fresh["disk"] = state.snapshot.get("disk")
        replan = checked_plan(fresh, state.policy, Selection(**plan["selection"]), state.connection)
        if set(replan["hashes"]) != set(plan["hashes"]) or {f["path"] for f in replan["files"]} != {f["path"] for f in plan["files"]}:
            raise ValueError("重新核对后的清单发生变化，请重新审核")
        if replan.get('directories', []) != plan.get('directories', []):
            raise ValueError('关联目录清单发生变化，请重新审核')
        if set(replan.get('unmeasured_files', [])) != set(plan.get('unmeasured_files', [])):
            raise ValueError('未统计目录的文件清单发生变化，请重新审核')
        if {t['hash'] for t in replan.get('overridden_tasks', [])} - {t['hash'] for t in plan.get('overridden_tasks', [])}:
            raise ValueError('新增受保护任务，请重新生成清单并确认解除保护')
        files = plan["files"]
        if files:
            with nas_client(state.connection) as nas:
                result = nas.run({"op": "check", "capture_space": True, "files": files, "roots": plan["roots"], "excludes": scan_excludes(fresh, state.policy),
                                  'retained_paths': replan['reference_paths'], **scope_options})
            if result.get("space"):
                report["space"] = {"before": result["space"]}
                checkpoint()
            if any(not r["ok"] for r in result["results"]):
                bad = [r for r in result["results"] if not r.get("ok")]
                samples = [os.path.basename(str(r.get("path") or "")) for r in bad[:2] if r.get("path")]
                sample_txt = f"（如 {'、'.join(samples)}{' 等' if len(bad) > 2 else ''}）" if samples else ""
                raise ValueError(f"{len(bad)} 个文件自预览后发生变化或已不存在{sample_txt}；尚未移除任务，请先点击「核对 NAS 变化」刷新后再清理")
        # Recheck after the potentially long preflight, immediately before the first write.
        if task_fingerprint(qb.infos()) != plan["task_fingerprint"]:
            raise ValueError("核对期间任务发生变化，已停止")
        if plan["hashes"]:
            progress(0, 0, "移除已审核任务，保留全部文件")
            task_op = operations.begin(report, 'tasks', plan['hashes'], checkpoint)
            qb.delete_tasks(plan["hashes"])
        selected = set(plan["hashes"])
        remaining = [t for t in fresh["torrents"] if t["hash"] not in selected]
        expected = task_fingerprint(remaining)
        for _ in range(20):
            current = qb.infos()
            for ident in sorted(selected - {t['hash'] for t in current}):
                operations.confirm(report, task_op, ident)
            checkpoint()
            if not selected & {t["hash"] for t in current}:
                break
            time.sleep(0.25)
        if task_fingerprint(current) != expected:
            raise ValueError("移除后的任务状态与预期不符，已停止文件删除")
        if files:
            with nas_client(state.connection) as nas:
                # Keep links to one inode in the same remote call, so own unlink changes
                # can be distinguished from external file changes.
                inode_groups = collections.defaultdict(list)
                for f in files:
                    inode_groups[(f["dev"], f["ino"])].append(f)
                batches, batch = [], []
                for inode_files in inode_groups.values():
                    if batch and len(batch) + len(inode_files) > DELETE_BATCH_SIZE:
                        batches.append(batch)
                        batch = []
                    batch.extend(inode_files)
                if batch:
                    batches.append(batch)
                disk_by_inode = collections.defaultdict(list)
                for f in (fresh.get('disk') or {}).get('files', []):
                    if f.get('dev') is not None and f.get('ino') is not None:
                        disk_by_inode[(f['dev'], f['ino'])].append(f['path'])
                deleted_set = set(report['deleted_files'])
                done = 0
                for batch in batches:
                    if task_fingerprint(qb.infos()) != expected:
                        raise ValueError("检测到新增、移动或变化的任务，已停止后续文件删除")
                    affected = {(f['dev'], f['ino']) for f in batch}
                    peers = [p for key in affected for p in disk_by_inode.get(key, ()) if p not in deleted_set]
                    report['pending_metadata'] = sorted(set(peers) | {f['path'] for f in batch})
                    op = operations.begin(report, 'files', [f['path'] for f in batch], checkpoint)
                    results = nas.run({"op": "delete", "files": batch, "roots": plan["roots"], "excludes": scan_excludes(fresh, state.policy),
                                       'retained_paths': replan['reference_paths'], **scope_options})
                    returned = [r['path'] for r in results['results']]
                    if len(set(returned)) != len(returned) or not set(returned) <= set(op['items']) or (not any(not r['ok'] for r in results['results']) and set(returned) != set(op['items'])):
                        raise RuntimeError('NAS 删除回执不完整，需核对本批结果')
                    for r in results["results"]:
                        if r["ok"]:
                            operations.confirm(report, op, r['path'], stat=r.get('stat'))
                            deleted_set.add(r['path'])
                        else:
                            report["skipped"].append({"path": r["path"], "reason": r["error"]})
                            if r.get('recovery_path'):
                                report.setdefault('recovery_paths', {})[r['path']] = r['recovery_path']
                    # A valid response terminates the batch on its first failure.
                    op['pending'] = [r['path'] for r in results['results'] if r.get('recovery_path')]
                    if all(r['ok'] for r in results['results']):
                        report['pending_metadata'] = []
                    checkpoint()
                    done += len(results["results"])
                    progress(done, len(files), "删除审核过且未发生变化的文件")
                    if report["skipped"]:
                        raise ValueError("部分文件发生变化，已停止后续删除；请查看执行记录")
                if plan.get('directories'):
                    if task_fingerprint(qb.infos()) != expected:
                        raise ValueError('检测到任务变化，已停止空目录清理')
                    progress(0, len(plan['directories']), '清理已审核且因本次删除变空的目录')
                    op = operations.begin(report, 'directories', [d['path'] for d in plan['directories']], checkpoint)
                    results = nas.run({'op': 'rmdir', 'directories': plan['directories'], 'roots': plan['roots'], 'excludes': scan_excludes(fresh, state.policy), **scope_options})
                    returned = [r['path'] for r in results['results']]
                    recovery = [r for r in results['results'] if r.get('recovery_path')]
                    if (len(set(returned)) != len(returned) or not set(returned) <= set(op['items'])
                            or not recovery and set(returned) != set(op['items'])):
                        raise RuntimeError('NAS 空目录回执不完整，需核对本批结果')
                    for item in results['results']:
                        if item['ok']:
                            operations.confirm(report, op, item['path'])
                        else:
                            report['kept_directories'].append({'path': item['path'], 'reason': item['error']})
                            if item.get('recovery_path'):
                                report.setdefault('recovery_paths', {})[item['path']] = item['recovery_path']
                            elif item['path'] in op['pending']:
                                op['pending'].remove(item['path'])
                    if recovery:
                        op['pending'] = [r['path'] for r in recovery]
                        raise ValueError('空目录暂存操作未完成，已停止；请查看历史记录中的暂存位置')
                    if op['pending']:
                        raise RuntimeError('NAS 空目录回执不完整，需核对本批结果')
                    checkpoint()
        report["status"] = "done"
    except JobCancelled as exc:
        report['removed_tasks'] = sorted(set(report['removed_tasks']) | getattr(qb, 'confirmed_removed', set()))
        for op in operations.pending(report):
            if op['kind'] == 'tasks':
                for ident in set(op['pending']) & set(report['removed_tasks']):
                    operations.confirm(report, op, ident)
        report["status"] = "cancelled"
        report["error"] = str(exc)
        if operations.pending(report) or report.get('pending_metadata'):
            progress(0, 0, '任务已中断，正在只读核对当前批次结果；不会继续删除')
            reconcile_report(report)
        raise
    except Exception as exc:
        report['removed_tasks'] = sorted(set(report['removed_tasks']) | getattr(qb, 'confirmed_removed', set()))
        for op in operations.pending(report):
            if op['kind'] == 'tasks':
                for ident in set(op['pending']) & set(report['removed_tasks']):
                    operations.confirm(report, op, ident)
        report["status"] = "error"
        report["error"] = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__
        if operations.pending(report) or report.get('pending_metadata'):
            progress(0, 0, '操作回执未完整收到，正在只读核对本批任务和路径；不会重复删除')
            reconcile_report(report)
        raise
    finally:
        progress(0, 0, '正在核实已删任务、路径与磁盘可用空间，不重新扫描目录')
        verify_report(report, qb.infos)
        report["finished"] = time.time()
        checkpoint()
        store_cleanup(report)
        qb.close()


def execute_and_sync(plan, progress, confirm_protected=False, confirm_unmeasured=False, auto_sync_disk=False):
    """Finish the reviewed cleanup, then refresh downloader metadata in the same job."""
    try:
        execute_plan(plan, progress, confirm_protected, confirm_unmeasured)
    finally:
        report = state.report
        if report and report.get('plan_id') == plan['id']:
            if report.get('status') == 'cancelled':
                if state.snapshot:
                    store_snapshot({**state.snapshot, 'needs_refresh': True,
                                    'refresh_reason': '清理已中途中断（已完成部分已保留），请同步下载器变化后继续操作。'})
                save('last_report.json', report)
                save('execution-' + plan['id'] + '.json', report)
                return
            progress(0, 0, '清理已结束，正在自动同步下载器与 NAS 变化')
            try:
                sync_qb(lambda done, total, message: progress(done, total, '自动同步 · ' + message))
                disk_synced = False
                if (
                    auto_sync_disk
                    and (plan.get('files') or report.get('status') == 'error')
                    and state.connection.ssh_enabled
                    and state.connection.ssh_host
                    and state.disk_cache
                    and state.snapshot
                    and state.snapshot.get('files_complete')
                    and root_paths(state.snapshot, state.policy)
                ):
                    try:
                        sync_disk(lambda done, total, message: progress(done, total, '自动核对 NAS · ' + message), force=False)
                        disk_synced = True
                    except Exception:
                        pass
                pending = bool(state.snapshot.get('needs_refresh'))
                report['auto_sync'] = {'status': 'pending' if pending else 'done', 'finished': time.time(),
                                       'message': state.snapshot.get('refresh_reason', '') if pending else (
                                           '任务列表与 NAS 变化已自动更新' if disk_synced else '任务列表已自动更新，NAS 磁盘缓存已保留'
                                       )}
            except Exception as exc:
                # An offline downloader must not turn a successful deletion into a failed deletion.
                message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__
                report['auto_sync'] = {'status': 'error', 'finished': time.time(), 'message': message}
                if state.snapshot:
                    store_snapshot({**state.snapshot, 'needs_refresh': True,
                                    'refresh_reason': '清理结果已保存，但自动同步未完成。请检查下载器连接后重试同步。'})
            save('last_report.json', report)
            save('execution-' + plan['id'] + '.json', report)
            removed_tasks = len(report.get('removed_tasks') or ())
            deleted_files = len(report.get('deleted_files') or ())
            freed_bytes = int(report.get('freed_bytes') or 0)
            freed_gib = freed_bytes / (1024 ** 3)
            errors = report.get('errors') or []
            has_err = bool(errors)
            title = 'SeedHarbor 清理完成（有告警）' if has_err else 'SeedHarbor 清理完成'
            body = f'释放 {freed_gib:.2f} GiB · 移除任务 {removed_tasks} 个 · 删除文件 {deleted_files} 个'
            if has_err:
                body += f' · 异常 {len(errors)} 项'
            state.notifier.dispatch(state.notifications, 'cleanup', title=title, body=body, is_error=has_err)


@app.post("/api/execute")
def execute(req: Execute):
    with state.lock:
        idle_required()
        if req.confirmation != "确认清理":
            raise HTTPException(400, "请输入“确认清理”后执行")
        selected_plan = state.plans.get(req.plan_id)
        if not selected_plan:
            raise HTTPException(400, "清理预览已失效，请重新生成")
        if selected_plan.get('overridden_tasks') and not req.confirm_protected:
            raise HTTPException(400, '请额外确认本次清理受保护任务；原保护规则会继续保留')
        if selected_plan.get('unmeasured_files') and not req.confirm_unmeasured:
            raise HTTPException(400, '请二次确认清理原未统计目录的文件')
        # Allocation and consumption share one lock. Even a fast completed job
        # cannot allow a concurrent request to reuse this one-time plan.
        save("plan-" + selected_plan["id"] + ".json", selected_plan)
        response = start_job("执行审核清单", lambda progress: execute_and_sync(selected_plan, progress, req.confirm_protected, req.confirm_unmeasured, req.auto_sync_disk), kind="execute")
        response["plan_id"] = selected_plan["id"]
        state.plans.pop(req.plan_id, None)
        return response


def retry_reconciliation(ident: str):
    with state.lock:
        idle_required()
        value = execution_history.detail(DATA, ident, state.report)
        if value is None:
            raise HTTPException(404, '未找到这条清理记录')
        record = value['raw']
        if not operations.pending(record) and not record.get('pending_metadata'):
            raise ValueError('这条记录没有待核实的结果')
        if record.get('scope') != cleanup_scope():
            raise ValueError('请恢复原下载器和 NAS 连接后核对结果')
        def work(progress):
            progress(0, 0, '仅核对上次操作涉及的任务和路径，不执行删除')
            reconcile_report(record)
            record['status'] = 'error'
            record.setdefault('error', '上次清理中断，已核对可确认的结果；没有继续执行删除')
            checkpoint_report(record)
            store_cleanup(record)
            sync_qb(progress)
            if operations.pending(record) or record.get('pending_metadata'):
                raise ValueError('部分结果仍无法核实，请检查连接或路径权限后重试核对')
        response = start_job('核对清理结果', work, kind='reconcile')
        response['plan_id'] = ident
        return response


def verify_history(ident: str):
    with state.lock:
        idle_required()
        value = execution_history.detail(DATA, ident, state.report)
        if value is None:
            raise HTTPException(404, '未找到这条清理记录')
        record = value['raw']
        if record.get('scope') != cleanup_scope():
            raise ValueError('请恢复原下载器和 NAS 连接后核实结果')
        if operations.pending(record) or record.get('pending_metadata'):
            raise ValueError('请先使用“核对结果”处理回执未确认的项目')
        if not any(record.get(key) for key in ('removed_tasks', 'deleted_files', 'removed_directories')):
            raise ValueError('这条记录没有已完成的删除项目，无需重新核实')
        def work(progress):
            progress(0, 0, '核实记录中的任务和文件当前是否仍不存在，不执行删除')
            verify_report(record)
            with state.lock:
                save('execution-' + ident + '.json', record, durable=True)
                if state.report and state.report.get('plan_id') == ident:
                    state.report = record
                    save('last_report.json', record, durable=True)
            # No downloader refresh or rescan: this job reads explicit outcomes only.
        response = start_job('核实清理结果', work, kind='verify')
        response['plan_id'] = ident
        return response


# Routers share the same state and guards. Device factories are resolved at call
# time so test adapters and desktop shutdown behavior keep their existing scope.
app.include_router(update_routes.create_router(
    state=state, idle_required=idle_required, start_job=start_job, transfer_body=transfer_body))
app.include_router(diagnostic_routes.create_router(
    state=state, idle_required=idle_required, start_job=start_job,
    current_roots=lambda: root_paths(state.snapshot or {'torrents': []}, state.policy),
    connection_scope=connection_scope,
    collect=lambda config, roots, progress: diagnostics.collect(
        config, roots, state.connection_status, QBClient, TransmissionClient, nas_client, progress),
    support_export=diagnostics.support_export))

app.include_router(history_routes.create_router(
    current_state=lambda: state, data_directory=DATA, idle_required=idle_required,
    read=read, save=save, reconcile=lambda ident: retry_reconciliation(ident),
    verify=lambda ident: verify_history(ident)))
app.include_router(connection_routes.create_router(
    current_state=lambda: state, idle_required=idle_required, save=save,
    save_credentials=lambda value: credentials.save_passwords(DATA, value),
    qb_factory=lambda: QBClient, tr_factory=lambda: TransmissionClient,
    nas_factory=nas_client, inspect_host_fn=lambda: inspect_host))
app.include_router(catalog_routes.create_router(
    current_state=lambda: state, data_directory=DATA, idle_required=idle_required,
    save=save, apply_label_matches=apply_label_matches))
_torrent_router = torrent_routes.create_router(
    current_state=lambda: state, idle_required=idle_required, data_view=data,
    store_snapshot=store_snapshot, qb_factory=lambda: QBClient,
    tr_factory=lambda: TransmissionClient)
_client_hub = getattr(_torrent_router, 'client_hub', None)
app.include_router(_torrent_router)
app.include_router(notification_routes.create_router(
    current_state=lambda: state, settings_writable_required=settings_writable_required,
    save=save, save_notification_secret=lambda url: credentials.save_notification_secret(DATA, url)))
app.include_router(transfer_routes.create_router(
    current_state=lambda: state, idle_required=idle_required, start_job=start_job,
    data_view=data, save=save, qb_factory=lambda: QBClient,
    tr_factory=lambda: TransmissionClient))

from .api.site_ops import register_site_ops_routes as _register_site_ops_routes
from .api.plugins import register_plugin_routes as _register_plugin_routes
from .plugin_center import PluginCenter as _PluginCenter

_site_ops_router = _register_site_ops_routes(
    app,
    current_state=lambda: state,
    data_dir=lambda: DATA,
    save_json=save,
    settings_writable_required=settings_writable_required,
    idle_required=idle_required,
    qb_factory=lambda: QBClient,
    tr_factory=lambda: TransmissionClient,
)


def _plugin_bark_notify(title: str, body: str) -> None:
    try:
        cfg = state.notifications
        url = str(getattr(cfg, 'bark_url', '') or '').strip().rstrip('/')
        if not getattr(cfg, 'bark_enabled', False) or not url:
            return
        payload = {'title': title, 'body': body, 'group': getattr(cfg, 'bark_group', '') or 'SeedHarbor'}
        sound = getattr(cfg, 'bark_sound', '')
        if sound:
            payload['sound'] = sound
        httpx.post(url, json=payload, timeout=10.0)
    except Exception:
        pass


_plugin_center = _PluginCenter(
    current_state=lambda: state,
    data_dir=lambda: DATA,
    read_json=read,
    save_json=save,
    run_checkin=_site_ops_router.ops['checkin'],
    run_sync=_site_ops_router.ops['sync'],
    run_search=_site_ops_router.ops['search'],
    run_push=_site_ops_router.ops['push'],
    client_hub_getter=lambda: _client_hub,
    notify_bark=_plugin_bark_notify,
)
_register_plugin_routes(
    app,
    plugin_center=_plugin_center,
    settings_writable_required=settings_writable_required,
)
_plugin_center.start_scheduler()
