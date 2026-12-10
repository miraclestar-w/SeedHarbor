"""Safe qBittorrent -> Transmission torrent transfer engine with 100% verify gate."""
from __future__ import annotations

import base64
import posixpath
import re
import time
from typing import Iterable

from .models import Connection, TransferPathRule

TR_STATUS_STOPPED = 0
TR_STATUS_CHECK_WAIT = 1
TR_STATUS_CHECK = 2
STOP_GRACE_SEC = 5.0

QB_BUSY_STATES = frozenset({
    'checkingUP', 'checkingDL', 'checkingResumeData', 'moving', 'allocating', 'metaDL',
    'downloading', 'stalledDL', 'queuedDL', 'forcedDL', 'pausedDL', 'stoppedDL',
})

DEAD_TRACKER_KEYWORDS = (
    'not exist',
    'not registered',
    'unregistered',
    'deleted',
    'banned',
    '种子不存在',
    '种子已被删除',
)


def _match_dead_message(msg: str) -> bool:
    low = str(msg or '').lower()
    return bool(low) and any(kw in low for kw in DEAD_TRACKER_KEYWORDS)


def _extract_dead_reason(row: dict) -> str:
    if not isinstance(row, dict):
        return ''
    for anom in row.get('anomalies') or ():
        if not isinstance(anom, dict):
            continue
        msg = str(anom.get('message') or '').strip()
        if msg and _match_dead_message(msg):
            return msg
        if anom.get('type') == 'removed':
            return msg or str(anom.get('label') or '站点返回种子不存在')
    for tr_item in row.get('trackers') or ():
        if not isinstance(tr_item, dict):
            continue
        msg = str(tr_item.get('message') or tr_item.get('msg') or '').strip()
        if msg and _match_dead_message(msg):
            return msg
    for field in ('tracker_msg', 'tracker_message', 'tracker_error', 'error_string', 'msg', 'message'):
        msg = str(row.get(field) or '').strip()
        if msg and _match_dead_message(msg):
            return msg
    return ''


def _bdecode_at(buf: bytes, idx: int):
    token = buf[idx:idx + 1]
    if token == b'i':
        end = buf.index(b'e', idx + 1)
        return int(buf[idx + 1:end]), end + 1
    if token == b'l':
        items = []
        pos = idx + 1
        while buf[pos:pos + 1] != b'e':
            val, pos = _bdecode_at(buf, pos)
            items.append(val)
        return items, pos + 1
    if token == b'd':
        out = {}
        pos = idx + 1
        while buf[pos:pos + 1] != b'e':
            key, pos = _bdecode_at(buf, pos)
            val, pos = _bdecode_at(buf, pos)
            out[key] = val
        return out, pos + 1
    if token and token.isdigit():
        colon = buf.index(b':', idx)
        length = int(buf[idx:colon])
        start = colon + 1
        return buf[start:start + length], start + length
    raise ValueError('invalid bencode')


def inspect_torrent_bytes(raw: bytes) -> dict:
    """Extract info.name and tracker URLs from a raw .torrent payload."""
    try:
        root, _ = _bdecode_at(raw, 0)
        if not isinstance(root, dict):
            return {'name': '', 'trackers': []}
        info = root.get(b'info')
        name = ''
        if isinstance(info, dict):
            raw_name = info.get(b'name.utf-8') or info.get(b'name') or b''
            if isinstance(raw_name, bytes):
                name = raw_name.decode('utf-8', errors='replace')
        trackers = []
        ann = root.get(b'announce')
        if isinstance(ann, bytes) and ann:
            trackers.append(ann.decode('utf-8', errors='replace').strip())
        ann_list = root.get(b'announce-list')
        if isinstance(ann_list, list):
            for tier in ann_list:
                if isinstance(tier, list):
                    for item in tier:
                        if isinstance(item, bytes) and item:
                            trackers.append(item.decode('utf-8', errors='replace').strip())
        return {'name': name, 'trackers': list(dict.fromkeys(t for t in trackers if t))}
    except Exception:
        return {'name': '', 'trackers': []}


def parse_qb_version(version_text: str) -> tuple[int, int, int] | None:
    m = re.search(r'(\d+)\.(\d+)(?:\.(\d+))?', str(version_text or ''))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def _norm_prefix(value: str) -> str:
    text = str(value or '').strip().replace('\\', '/')
    if text == '/':
        return '/'
    return text.rstrip('/')


def convert_path(path: str, rules: Iterable[TransferPathRule | dict]) -> str:
    """Convert a source save_path into a target download-dir using first-match prefix rules."""
    normalized = _norm_prefix(path)
    if not normalized:
        return ''
    for item in rules or ():
        rule = item if isinstance(item, TransferPathRule) else TransferPathRule(**item)
        mode = rule.mode
        src = _norm_prefix(rule.source_prefix)
        dst = _norm_prefix(rule.target_prefix)
        if mode == 'eq':
            if not src or normalized == src or normalized.startswith(src + '/'):
                return normalized
        elif mode == 'replace':
            if not src:
                continue
            if normalized == src:
                return dst or '/'
            if src == '/':
                return (dst + normalized) if dst else normalized
            if normalized.startswith(src + '/'):
                rest = normalized[len(src):]
                return (dst + rest) if dst else (rest or '/')
        elif mode == 'add':
            if not dst:
                continue
            if not src or normalized == src or normalized.startswith(src + '/'):
                return dst + '/' + normalized.lstrip('/')
        elif mode == 'sub':
            if not src:
                continue
            if normalized == src:
                return '/'
            if normalized.startswith(src + '/'):
                return normalized[len(src):] or '/'
    return normalized


def list_transfer_endpoints(connection: Connection) -> dict:
    sources = []
    targets = []
    if connection.qb_enabled and connection.qb_url:
        sources.append({'id': 'qb', 'kind': 'qb', 'name': 'qBittorrent (主)', 'url': connection.qb_url})
    if connection.transmission_enabled and connection.transmission_url:
        targets.append({'id': 'transmission', 'kind': 'transmission', 'name': 'Transmission (主)', 'url': connection.transmission_url})
    for dl in connection.extra_downloaders:
        if not dl.enabled or not dl.url:
            continue
        entry = {'id': dl.id, 'kind': dl.kind, 'name': dl.name or dl.id, 'url': dl.url}
        if dl.kind == 'qb':
            sources.append(entry)
        elif dl.kind == 'transmission':
            targets.append(entry)
    return {'sources': sources, 'targets': targets}


def resolve_endpoint_connection(connection: Connection, endpoint_id: str, expected_kind: str) -> Connection:
    if endpoint_id == 'qb':
        if expected_kind != 'qb' or not (connection.qb_enabled and connection.qb_url):
            raise ValueError('未启用主 qBittorrent 下载器')
        return Connection(
            qb_enabled=True, qb_url=connection.qb_url,
            qb_username=connection.qb_username, qb_password=connection.qb_password,
        )
    if endpoint_id == 'transmission':
        if expected_kind != 'transmission' or not (connection.transmission_enabled and connection.transmission_url):
            raise ValueError('未启用主 Transmission 下载器')
        return Connection(
            transmission_enabled=True, transmission_url=connection.transmission_url,
            transmission_username=connection.transmission_username,
            transmission_password=connection.transmission_password,
        )
    for dl in connection.extra_downloaders:
        if dl.id == endpoint_id and dl.enabled and dl.url:
            if dl.kind != expected_kind:
                raise ValueError(f'下载器 {dl.name or dl.id} 类型不是 {expected_kind}')
            return dl.as_connection()
    raise ValueError(f'未找到已启用的下载器：{endpoint_id}')


def strip_client_prefix(ident: str, client_id: str) -> str:
    text = str(ident or '').strip()
    if client_id == 'qb' and ':' not in text:
        return text.lower()
    if text.startswith(client_id + ':'):
        return text[len(client_id) + 1:].lower()
    if ':' in text:
        return text.split(':', 1)[1].lower()
    return text.lower()


def _matches_source_ident(ident: str, source_id: str) -> bool:
    text = str(ident or '').strip()
    if not text:
        return False
    if source_id == 'qb':
        return ':' not in text or text.startswith('qb:')
    return text.startswith(source_id + ':') or ':' not in text


def ledger_key(source_id: str, target_id: str, raw_hash: str) -> str:
    return f'{source_id}->{target_id}:{str(raw_hash).lower()}'


def _parse_tags(raw_tags) -> list[str]:
    if isinstance(raw_tags, list):
        return [str(x).strip() for x in raw_tags if str(x).strip()]
    return [x.strip() for x in str(raw_tags or '').split(',') if x.strip()]


def preview_transfer(
    *,
    connection: Connection,
    source_id: str,
    target_id: str,
    path_rules: list[TransferPathRule],
    qb_factory,
    tr_factory,
    ledger: dict | None = None,
    hashes: list[str] = (),
    resource_ids: list[str] = (),
    site_id: str = '',
    tag_filter: str = '',
    dir_filter: str = '',
    min_idle_days: int = 0,
    data_view: dict | None = None,
    skip_transferred: bool = True,
    skip_dead: bool = True,
) -> dict:
    src_conn = resolve_endpoint_connection(connection, source_id, 'qb')
    dst_conn = resolve_endpoint_connection(connection, target_id, 'transmission')
    ledger = ledger or {}

    # Build optional filter set from hashes / resource_ids / site_id using current data_view.
    selected_hashes: set[str] | None = None
    site_name_by_hash: dict[str, str] = {}
    dead_reason_by_hash: dict[str, str] = {}
    if data_view:
        for t in (*(data_view.get('tasks') or ()), *(data_view.get('torrents') or ())):
            th = str(t.get('hash', ''))
            if not th or not _matches_source_ident(th, source_id):
                continue
            raw_h = strip_client_prefix(th, source_id)
            if not raw_h:
                continue
            if raw_h not in site_name_by_hash and t.get('site_name'):
                site_name_by_hash[raw_h] = t.get('site_name', '')
            if raw_h not in dead_reason_by_hash:
                dead_msg = _extract_dead_reason(t)
                if dead_msg:
                    dead_reason_by_hash[raw_h] = dead_msg

    if hashes or resource_ids or site_id:
        selected_hashes = set()
        for h in hashes or ():
            if _matches_source_ident(h, source_id):
                selected_hashes.add(strip_client_prefix(h, source_id))
        if data_view and (resource_ids or site_id):
            rid_set = set(resource_ids or ())
            for t in data_view.get('torrents') or ():
                th = str(t.get('hash', ''))
                if not _matches_source_ident(th, source_id):
                    continue
                if rid_set and t.get('resource_id') in rid_set:
                    selected_hashes.add(strip_client_prefix(th, source_id))
                elif site_id and (t.get('site_id') == site_id or t.get('site_name') == site_id):
                    selected_hashes.add(strip_client_prefix(th, source_id))

    qb = qb_factory(src_conn)
    tr = tr_factory(dst_conn)
    warnings = []
    try:
        qb_version = qb.login()
        parsed_ver = parse_qb_version(qb_version)
        if parsed_ver and parsed_ver < (4, 5, 0):
            warnings.append(f'源 qBittorrent 版本为 {qb_version}（低于 4.5.0），可能不支持 Web API 导出 .torrent 文件。')
        qb_tasks = qb.infos()

        tr.login()
        tr_rows = tr.torrent_rows(['hashString', 'name', 'downloadDir', 'status', 'error', 'labels', 'totalSize'])
        tr_by_hash = {str(r.get('hash_string', '')).lower(): r for r in tr_rows if r.get('hash_string')}
        tr_hashes = set(tr_by_hash.keys())
    finally:
        qb.close()
        tr.close()

    # Live per-downloader task counts (total / active / paused / error)
    def _qb_stats(tasks):
        st = {'total': len(tasks), 'active': 0, 'paused': 0, 'error': 0, 'size': 0}
        for t in tasks:
            st['size'] += int(t.get('size') or t.get('total_size') or 0)
            s = str(t.get('state') or '')
            if s in ('error', 'missingFiles'):
                st['error'] += 1
            elif s in ('pausedUP', 'pausedDL', 'stoppedUP', 'stoppedDL'):
                st['paused'] += 1
            else:
                st['active'] += 1
        return st

    def _tr_stats(rows):
        st = {'total': len(rows), 'active': 0, 'paused': 0, 'error': 0, 'size': 0}
        for r in rows:
            st['size'] += int(r.get('total_size') or 0)
            if int(r.get('error') or 0) != 0:
                st['error'] += 1
            elif int(r.get('status') or 0) == TR_STATUS_STOPPED:
                st['paused'] += 1
            else:
                st['active'] += 1
        return st

    client_stats = {'source': _qb_stats(qb_tasks), 'target': _tr_stats(tr_rows)}

    tag_q = str(tag_filter or '').strip().lower()
    dir_q = _norm_prefix(dir_filter)
    now_ts = time.time()
    min_idle_sec = max(0, int(min_idle_days or 0)) * 86400
    items = []
    counts = {'total': 0, 'ready': 0, 'skip_exists': 0, 'skip_incomplete': 0, 'skip_transferred': 0, 'skip_dead': 0}
    ready_bytes = 0
    seen_dirs = set()

    for task in qb_tasks:
        raw_h = str(task.get('hash', '')).lower()
        if not raw_h:
            continue
        save_path = str(task.get('save_path', '') or '').strip()
        if save_path:
            seen_dirs.add(_norm_prefix(save_path))
        if selected_hashes is not None and raw_h not in selected_hashes:
            continue
        tags = _parse_tags(task.get('tags', ''))
        category = str(task.get('category', '') or '').strip()
        if tag_q and not any(tag_q in x.lower() for x in [*tags, category]):
            continue
        norm_save = _norm_prefix(save_path)
        if dir_q and not (norm_save == dir_q or norm_save.startswith(dir_q + '/')):
            continue
        last_act = int(task.get('last_activity') or task.get('completion_on') or task.get('added_on') or 0)
        if min_idle_sec > 0 and last_act > 0 and (now_ts - last_act) < min_idle_sec:
            continue

        target_path = convert_path(save_path, path_rules)
        progress = float(task.get('progress') or 0.0)
        state_name = str(task.get('state', '') or '')
        size = int(task.get('size') or task.get('total_size') or 0)

        status = 'ready'
        reason = '可自动转种（校验 100% 后自动切到 TR）'
        if raw_h in tr_hashes:
            status = 'skip_exists'
            reason = '目标 Transmission 已存在同 Hash 任务'
        elif skip_transferred and ledger.get(ledger_key(source_id, target_id, raw_h), {}).get('status') == 'ok':
            status = 'skip_transferred'
            reason = '迁移账本已记录成功（如需重跑可取消“跳过已迁移”）'
        elif progress < 0.9999 or state_name in QB_BUSY_STATES:
            status = 'skip_incomplete'
            reason = f'源任务未完成或正在忙碌（进度 {progress * 100:.1f}%，状态 {state_name or "-"}）'
        elif skip_dead and raw_h in dead_reason_by_hash:
            status = 'skip_dead'
            reason = f'疑似红种/已被站点删除（{dead_reason_by_hash[raw_h][:80]}）'

        counts['total'] += 1
        counts[status] += 1
        if status == 'ready':
            ready_bytes += size
        items.append({
            'hash': raw_h,
            'name': str(task.get('name', '') or raw_h),
            'size': size,
            'progress': round(progress, 4),
            'state': state_name,
            'site_name': site_name_by_hash.get(raw_h, ''),
            'tags': tags,
            'tr_labels': list((tr_by_hash.get(raw_h) or {}).get('labels') or ()),
            'category': category,
            'source_path': save_path,
            'target_path': target_path,
            'last_activity': last_act,
            'status': status,
            'reason': reason,
        })

    # Also include already-transferred torrents that now live ONLY in TR (source deleted from qB!)
    qb_hash_set = {str(t.get('hash', '')).lower() for t in qb_tasks if t.get('hash')}
    transferred_only = []
    for r in tr_rows:
        rh = str(r.get('hash_string', '')).lower()
        if not rh or rh in qb_hash_set:
            continue
        led = ledger.get(ledger_key(source_id, target_id, rh))
        tr_labels = list(r.get('labels') or ())
        st_code = int(r.get('status') or 0)
        err_code = int(r.get('error') or 0)
        tr_state = '错误' if err_code else ('暂停' if st_code == TR_STATUS_STOPPED else '做种中')
        transferred_only.append({
            'hash': rh,
            'name': str(r.get('name', '') or rh),
            'size': int(r.get('total_size') or 0),
            'progress': 1.0,
            'state': tr_state,
            'site_name': site_name_by_hash.get(rh, ''),
            'tags': tr_labels,
            'tr_labels': tr_labels,
            'category': '',
            'source_path': (led or {}).get('source_path') or str(r.get('download_dir', '') or ''),
            'target_path': str(r.get('download_dir', '') or ''),
            'status': 'transferred_in_tr',
            'reason': f'已在 TR（{tr_state}）' + (' · 由 SeedHarbor 转入' if led else ''),
        })

    return {
        'source_id': source_id,
        'target_id': target_id,
        'qb_version': qb_version,
        'warnings': warnings,
        'client_stats': client_stats,
        'counts': {**counts, 'in_tr_total': len(tr_rows)},
        'ready_bytes': ready_bytes,
        'directories': sorted(seen_dirs)[:40],
        'items': items,
        'transferred_items': transferred_only,
    }


def _compute_labels(task: dict, *, sync_tags: bool, sync_category_as_label: bool, extra_label: str) -> list[str]:
    labels = []
    if sync_tags:
        labels.extend(_parse_tags(task.get('tags', '')))
    if sync_category_as_label:
        cat = str(task.get('category', '') or '').strip()
        if cat:
            labels.append(cat)
    extra = str(extra_label or '').strip()
    if extra:
        labels.append(extra)
    return list(dict.fromkeys(labels))


def execute_transfer(
    *,
    connection: Connection,
    source_id: str,
    target_id: str,
    hashes: list[str],
    path_rules: list[TransferPathRule],
    switch_mode: str,
    sync_tags: bool,
    sync_category_as_label: bool,
    extra_label: str,
    verify_concurrency: int,
    skip_transferred: bool,
    qb_factory,
    tr_factory,
    ledger: dict,
    save_ledger,
    progress,
    cancel_event=None,
    poll_interval: float = 0.4,
    stall_timeout: float = 600.0,
    stop_grace_sec: float | None = None,
    on_report=None,
) -> dict:
    src_conn = resolve_endpoint_connection(connection, source_id, 'qb')
    dst_conn = resolve_endpoint_connection(connection, target_id, 'transmission')
    requested = [strip_client_prefix(h, source_id) for h in hashes if str(h or '').strip()]
    requested = list(dict.fromkeys(requested))
    if not requested:
        raise ValueError('请至少选择一个要迁移的任务')

    qb = qb_factory(src_conn)
    tr = tr_factory(dst_conn)
    started_at = time.time()
    results = []
    failed_tr_hashes = []
    paused_source_hashes = []
    cancelled = False
    counts_before = None
    counts_after = None
    summary = {'ok': 0, 'skip': 0, 'verify_failed': 0, 'error': 0, 'total': len(requested)}

    def _build_report() -> dict:
        return {
            'source_id': source_id,
            'target_id': target_id,
            'switch_mode': switch_mode,
            'started_at': started_at,
            'finished_at': time.time(),
            'cancelled': bool(cancelled or (cancel_event is not None and cancel_event.is_set())),
            'summary': dict(summary),
            'counts_before': counts_before,
            'counts_after': counts_after,
            'failed_tr_hashes': list(failed_tr_hashes),
            'paused_source_hashes': list(paused_source_hashes),
            'items': list(results),
        }

    try:
        progress(0, len(requested), '正在连接源 qBittorrent 与目标 Transmission...')
        qb.login()
        qb_by_hash = {str(t.get('hash', '')).lower(): t for t in qb.infos() if t.get('hash')}
        tr.login()
        tr_existing = {
            str(r.get('hash_string', '')).lower()
            for r in tr.torrent_rows(['hashString'])
            if r.get('hash_string')
        }
        counts_before = {'source': len(qb_by_hash), 'target': len(tr_existing)}
        counts_after = dict(counts_before)
        # If TR has incomplete-dir-enabled=True, temporarily disable it while verifying
        # existing completed files in download-dir, then restore it in finally.
        had_incomplete_dir = bool(getattr(tr, 'session', None) and tr.session.get('incomplete_dir_enabled'))
        if had_incomplete_dir and hasattr(tr, 'rpc'):
            try:
                tr.rpc('session-set', {'incomplete-dir-enabled': False})
            except Exception:
                had_incomplete_dir = False

        queue = []
        for raw_h in requested:
            task = qb_by_hash.get(raw_h)
            if not task:
                summary['error'] += 1
                results.append({'hash': raw_h, 'name': raw_h, 'status': 'error', 'message': '源 qBittorrent 中未找到该任务'})
                continue
            name = str(task.get('name', '') or raw_h)
            if raw_h in tr_existing:
                summary['skip'] += 1
                results.append({'hash': raw_h, 'name': name, 'status': 'skip', 'message': '目标 Transmission 已存在，已跳过'})
                continue
            if skip_transferred and ledger.get(ledger_key(source_id, target_id, raw_h), {}).get('status') == 'ok':
                summary['skip'] += 1
                results.append({'hash': raw_h, 'name': name, 'status': 'skip', 'message': '迁移账本已记录成功，已跳过'})
                continue
            prog_val = float(task.get('progress') or 0.0)
            state_name = str(task.get('state', '') or '')
            if prog_val < 0.9999 or state_name in QB_BUSY_STATES:
                summary['skip'] += 1
                results.append({'hash': raw_h, 'name': name, 'status': 'skip', 'message': f'源任务未完成或忙碌（{prog_val * 100:.1f}%）'})
                continue
            queue.append((raw_h, task))

        done_count = summary['skip'] + summary['error']
        active: dict[str, dict] = {}
        pending_switch: list[dict] = []
        window = max(1, min(4, int(verify_concurrency or 2)))
        ledger_dirty = 0

        def _flush_ledger(force: bool = False):
            nonlocal ledger_dirty
            if ledger_dirty and (force or ledger_dirty >= 10):
                save_ledger(ledger)
                ledger_dirty = 0

        def _record_switch_ok(item: dict):
            nonlocal done_count, ledger_dirty
            raw_h = item['hash']
            ctx = item['ctx']
            name = ctx['name']
            if switch_mode == 'delete_source':
                note = '校验 100%，已先停 qB 汇报下线并移除旧任务（保留文件），已启动 TR 做种'
            else:
                paused_source_hashes.append(raw_h)
                note = '校验 100%，已暂停 qB 汇报下线并启动 TR 做种'
            summary['ok'] += 1
            entry = {
                'hash': raw_h, 'name': name, 'status': 'ok',
                'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                'percent_done': 1.0, 'message': note, 'at': time.time(),
            }
            results.append(entry)
            ledger[ledger_key(source_id, target_id, raw_h)] = {
                'status': 'ok', 'name': name, 'source_path': ctx['source_path'],
                'target_path': ctx['target_path'], 'at': entry['at'], 'switch_mode': switch_mode,
            }
            ledger_dirty += 1
            _flush_ledger(False)
            done_count += 1

        def _record_switch_err(item: dict, exc: Exception):
            nonlocal done_count
            raw_h = item['hash']
            ctx = item['ctx']
            summary['error'] += 1
            results.append({
                'hash': raw_h, 'name': ctx['name'], 'status': 'error',
                'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                'percent_done': 1.0, 'message': f'校验已通过，但切换状态失败：{exc}',
            })
            done_count += 1

        def _complete_pending_switches(force_wait: bool = False):
            if not pending_switch:
                return
            if force_wait:
                earliest = min(item['ready_at'] for item in pending_switch)
                wait_s = earliest - time.time()
                if wait_s > 0:
                    time.sleep(wait_s)
            now_t = time.time()
            due = []
            remaining = []
            for item in pending_switch:
                if now_t >= item['ready_at']:
                    due.append(item)
                else:
                    remaining.append(item)
            pending_switch[:] = remaining
            if not due:
                return

            due_hashes = [item['hash'] for item in due]
            tr_ids = ['tr:' + h for h in due_hashes]
            if switch_mode == 'delete_source':
                qb_deleted = False
                try:
                    qb.delete_tasks(due_hashes)
                    qb_deleted = True
                    tr.start_torrents(tr_ids)
                except Exception as batch_exc:
                    if len(due) == 1:
                        _record_switch_err(due[0], batch_exc)
                    else:
                        for item in due:
                            raw_h = item['hash']
                            try:
                                if not qb_deleted:
                                    qb.delete_tasks([raw_h])
                                tr.start_torrents(['tr:' + raw_h])
                                _record_switch_ok(item)
                            except Exception as exc:
                                _record_switch_err(item, exc)
                else:
                    for item in due:
                        _record_switch_ok(item)
            else:
                try:
                    tr.start_torrents(tr_ids)
                except Exception as batch_exc:
                    if len(due) == 1:
                        _record_switch_err(due[0], batch_exc)
                    else:
                        for item in due:
                            raw_h = item['hash']
                            try:
                                tr.start_torrents(['tr:' + raw_h])
                                _record_switch_ok(item)
                            except Exception as exc:
                                _record_switch_err(item, exc)
                else:
                    for item in due:
                        _record_switch_ok(item)
            progress(done_count, len(requested), f'已处理 {done_count}/{len(requested)} · 成功 {summary["ok"]} / 校验失败 {summary["verify_failed"]}')

        def _finish_verified(raw_h: str, ctx: dict, tr_row: dict):
            nonlocal done_count, ledger_dirty
            pct = float(tr_row.get('percent_done') or 0.0)
            err_code = int(tr_row.get('error') or 0)
            err_str = str(tr_row.get('error_string') or '').strip()
            name = ctx['name']
            if pct >= 0.9999 and err_code == 0:
                if switch_mode in ('pause_source', 'delete_source'):
                    try:
                        # Always pause qB FIRST so libtorrent cleanly sends event=stopped to the PT tracker,
                        # then wait stop_grace_sec (non-blocking) before deleting qB task & starting TR.
                        qb.pause_tasks([raw_h])
                        grace_val = STOP_GRACE_SEC if stop_grace_sec is None else stop_grace_sec
                        grace = max(0.0, float(grace_val)) if poll_interval > 0 else 0.0
                        pending_switch.append({'hash': raw_h, 'ctx': ctx, 'ready_at': time.time() + grace})
                        if grace > 0:
                            progress(done_count, len(requested), f'已暂停 qB 等待站点下线（{len(pending_switch)} 个待启 TR）：{name[:36]}')
                    except Exception as exc:
                        summary['error'] += 1
                        done_count += 1
                        results.append({
                            'hash': raw_h, 'name': name, 'status': 'error',
                            'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                            'percent_done': pct, 'message': f'校验已通过，但暂停 qB 失败：{exc}',
                        })
                    return
                # verify_only mode
                summary['ok'] += 1
                entry = {
                    'hash': raw_h, 'name': name, 'status': 'ok',
                    'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                    'percent_done': 1.0, 'message': '校验 100%，TR 保持暂停、qB 未改动（仅校验模式）', 'at': time.time(),
                }
                results.append(entry)
                ledger[ledger_key(source_id, target_id, raw_h)] = {
                    'status': 'ok', 'name': name, 'source_path': ctx['source_path'],
                    'target_path': ctx['target_path'], 'at': entry['at'], 'switch_mode': switch_mode,
                }
                ledger_dirty += 1
                _flush_ledger(False)
            else:
                summary['verify_failed'] += 1
                failed_tr_hashes.append(raw_h)
                hint = ''
                if ctx.get('renamed_hint'):
                    hint = f'（检测到 qB 路径名与种子原名不一致：{ctx["renamed_hint"]}）'
                elif pct == 0:
                    hint = '（请检查目标路径映射或 TR 容器文件读取权限）'
                err_part = f'；TR 报错：{err_str}' if err_str else ''
                results.append({
                    'hash': raw_h, 'name': name, 'status': 'verify_failed',
                    'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                    'percent_done': round(pct, 4),
                    'message': f'TR 校验仅 {pct * 100:.1f}%，已保持 TR 暂停且未动 qB{err_part}{hint}',
                })
            done_count += 1
            progress(done_count, len(requested), f'已处理 {done_count}/{len(requested)} · 成功 {summary["ok"]} / 校验失败 {summary["verify_failed"]}')

        idx = 0
        while idx < len(queue) or active or pending_switch:
            _complete_pending_switches(force_wait=False)
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                if not active and not pending_switch:
                    break

            # Fill verification window if not cancelled.
            while not cancelled and idx < len(queue) and len(active) < window:
                raw_h, task = queue[idx]
                idx += 1
                name = str(task.get('name', '') or raw_h)
                src_path = str(task.get('save_path', '') or '').strip()
                dst_path = convert_path(src_path, path_rules)
                progress(done_count, len(requested), f'导出并推入 TR：{name[:48]}')
                try:
                    raw_bytes = qb.export_torrent(raw_h)
                    meta = inspect_torrent_bytes(raw_bytes)
                    renamed_hint = ''
                    content_path = str(task.get('content_path', '') or '').strip().replace('\\', '/').rstrip('/')
                    src_norm = src_path.replace('\\', '/').rstrip('/')
                    if content_path and meta['name']:
                        rel = content_path[len(src_norm) + 1:] if src_norm and content_path.startswith(src_norm + '/') else posixpath.basename(content_path)
                        top_segment = rel.split('/', 1)[0]
                        if top_segment and top_segment != meta['name']:
                            renamed_hint = f'{meta["name"]} → {top_segment}'

                    labels = _compute_labels(
                        task,
                        sync_tags=sync_tags,
                        sync_category_as_label=sync_category_as_label,
                        extra_label=extra_label,
                    )
                    b64 = base64.b64encode(raw_bytes).decode('ascii')
                    tr.add_torrents(files=[(raw_h + '.torrent', b64)], save_path=dst_path, tags=labels, paused=True)
                    # Transmission 4.0.x torrent-add may ignore labels; set directly via torrent-set in 1 RPC.
                    if labels:
                        try:
                            if hasattr(tr, 'rpc'):
                                tr.rpc('torrent-set', {'ids': [raw_h], 'labels': labels})
                            elif hasattr(tr, 'update_labels'):
                                tr.update_labels(['tr:' + raw_h], action='set', tags=labels)
                        except Exception:
                            pass

                    # Only fetch qB trackers if .torrent lacked announce/trackers (saves 1 HTTP call per torrent)
                    if not meta['trackers']:
                        try:
                            qb_trackers = qb.raw_trackers(raw_h)
                            if qb_trackers:
                                tr.add_trackers(['tr:' + raw_h], qb_trackers)
                        except Exception:
                            pass

                    tr.verify_torrents(['tr:' + raw_h])
                    now = time.time()
                    active[raw_h] = {
                        'name': name,
                        'source_path': src_path,
                        'target_path': dst_path,
                        'renamed_hint': renamed_hint,
                        'seen_checking': False,
                        'started_at': now,
                        'last_progress': -1.0,
                        'last_change_at': now,
                    }
                except Exception as exc:
                    summary['error'] += 1
                    done_count += 1
                    results.append({
                        'hash': raw_h, 'name': name, 'status': 'error',
                        'source_path': src_path, 'target_path': dst_path,
                        'message': f'导出或推送失败：{exc}',
                    })
                    progress(done_count, len(requested), f'处理失败：{name[:40]}')

            if not active:
                if pending_switch:
                    _complete_pending_switches(force_wait=True)
                continue

            if poll_interval > 0:
                time.sleep(poll_interval)

            states = tr.torrent_verify_states(['tr:' + h for h in active.keys()])
            now = time.time()
            finished_keys = []
            for raw_h, ctx in active.items():
                row = states.get(raw_h)
                if not row:
                    summary['error'] += 1
                    done_count += 1
                    results.append({
                        'hash': raw_h, 'name': ctx['name'], 'status': 'error',
                        'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                        'message': '推入 TR 后未能查询到任务状态',
                    })
                    finished_keys.append(raw_h)
                    continue
                st = int(row.get('status') or 0)
                recheck = float(row.get('recheck_progress') or 0.0)
                if recheck != ctx['last_progress']:
                    ctx['last_progress'] = recheck
                    ctx['last_change_at'] = now
                if st in (TR_STATUS_CHECK_WAIT, TR_STATUS_CHECK):
                    ctx['seen_checking'] = True
                    if now - ctx['last_change_at'] > stall_timeout:
                        summary['verify_failed'] += 1
                        failed_tr_hashes.append(raw_h)
                        done_count += 1
                        results.append({
                            'hash': raw_h, 'name': ctx['name'], 'status': 'verify_failed',
                            'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                            'percent_done': float(row.get('percent_done') or 0.0),
                            'message': 'TR 校验长时间无进度已超时，已保持 TR 暂停且未动 qB',
                        })
                        finished_keys.append(raw_h)
                    continue
                # Guard against async verify startup lag: if TR hasn't entered CHECK yet and
                # still reports 0% within the first ~2.5s, give it another poll cycle.
                pct_now = float(row.get('percent_done') or 0.0)
                if (
                    not ctx['seen_checking']
                    and pct_now < 0.0001
                    and int(row.get('error') or 0) == 0
                    and poll_interval > 0
                    and (now - ctx['started_at']) < max(2.5, poll_interval * 2.5)
                ):
                    continue
                _finish_verified(raw_h, ctx, row)
                finished_keys.append(raw_h)

            for k in finished_keys:
                active.pop(k, None)
            _complete_pending_switches(force_wait=False)

            if active:
                names = '、'.join(ctx['name'][:20] for ctx in list(active.values())[:2])
                progress(done_count, len(requested), f'正在校验 ({len(active)} 个进行中)：{names}')
        try:
            counts_after = {
                'source': len(qb.infos()),
                'target': len(tr.torrent_rows(['hashString'])),
            }
        except Exception:
            pass
    finally:
        if 'ledger_dirty' in locals():
            _flush_ledger(True)
        if 'had_incomplete_dir' in locals() and had_incomplete_dir and hasattr(tr, 'rpc'):
            try:
                tr.rpc('session-set', {'incomplete-dir-enabled': True})
            except Exception:
                pass
        if on_report is not None:
            try:
                on_report(_build_report())
            except Exception:
                pass
        qb.close()
        tr.close()

    return _build_report()


def cleanup_failed_tr(*, connection: Connection, target_id: str, hashes: list[str], tr_factory) -> dict:
    clean = list(dict.fromkeys(str(h or '').strip().lower() for h in hashes if str(h or '').strip()))
    if not clean:
        return {'removed': 0}
    tr_ids = [h if h.startswith('tr:') else 'tr:' + h for h in clean]
    dst_conn = resolve_endpoint_connection(connection, target_id, 'transmission')
    tr = tr_factory(dst_conn)
    try:
        tr.delete_tasks(tr_ids)
    finally:
        tr.close()
    return {'removed': len(tr_ids)}


def cleanup_source_qb(*, connection: Connection, source_id: str, hashes: list[str], qb_factory) -> dict:
    clean = list(dict.fromkeys(strip_client_prefix(h, source_id) for h in hashes if str(h or '').strip()))
    if not clean:
        return {'removed': 0}
    src_conn = resolve_endpoint_connection(connection, source_id, 'qb')
    qb = qb_factory(src_conn)
    try:
        qb.login()
        qb.delete_tasks(clean)
    finally:
        qb.close()
    return {'removed': len(clean)}
