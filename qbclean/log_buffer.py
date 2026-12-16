"""In-memory redacted ring buffer for backend runtime & error logs."""
from collections import deque
import logging
import threading
import time

from .qbit import redact_message

_MAX_RECORDS = 600
_lock = threading.Lock()
_records: deque[dict] = deque(maxlen=_MAX_RECORDS)
_installed = False


class RingLogHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:
            msg = str(record.getMessage())
        entry = {
            'ts': round(float(record.created or time.time()), 3),
            'level': record.levelname or 'INFO',
            'logger': record.name or 'root',
            'message': redact_message(msg)[:1200],
        }
        with _lock:
            _records.append(entry)


def install_log_buffer() -> None:
    global _installed
    if _installed:
        return
    with _lock:
        if _installed:
            return
        handler = RingLogHandler()
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter('%(message)s'))
        for name in ('', 'uvicorn', 'uvicorn.error', 'uvicorn.access', 'qbclean'):
            lg = logging.getLogger(name)
            if not any(isinstance(h, RingLogHandler) for h in lg.handlers):
                lg.addHandler(handler)
        _records.append({
            'ts': round(time.time(), 3),
            'level': 'INFO',
            'logger': 'server',
            'message': 'SeedHarbor 后端服务已启动，运行日志缓冲已开启',
        })
        _installed = True


def record_event(level: str, logger_name: str, message: str) -> None:
    entry = {
        'ts': round(time.time(), 3),
        'level': str(level or 'INFO').upper(),
        'logger': str(logger_name or 'qbclean'),
        'message': redact_message(str(message or ''))[:1200],
    }
    with _lock:
        _records.append(entry)


def get_logs(*, limit: int = 300, level: str = 'all', q: str = '') -> dict:
    with _lock:
        items = list(_records)
    lvl = str(level or 'all').strip().lower()
    if lvl == 'error':
        items = [x for x in items if x['level'] in ('ERROR', 'CRITICAL')]
    elif lvl == 'warn':
        items = [x for x in items if x['level'] in ('WARNING', 'WARN', 'ERROR', 'CRITICAL')]
    query = str(q or '').strip().lower()
    if query:
        items = [
            x for x in items
            if query in x['message'].lower() or query in x['logger'].lower() or query in x['level'].lower()
        ]
    total = len(items)
    safe_limit = max(1, min(int(limit or 300), _MAX_RECORDS))
    return {'total': total, 'lines': items[-safe_limit:]}
