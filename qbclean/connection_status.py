"""Lightweight, memory-only reachability observations; never a torrent/disk scan."""
import copy
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from .diagnostics import classify_error


class ConnectionStatus:
    def __init__(self):
        self.lock = threading.RLock()
        self.generation = 0
        self.checking = False
        self.values = {name: self.empty() for name in ('qb', 'transmission', 'nas')}

    @staticmethod
    def empty():
        return {'status': 'unknown', 'checked_at': None, 'last_success': None, 'latency_ms': None, 'detail': ''}

    def reset(self):
        with self.lock:
            self.generation += 1
            self.values = {name: self.empty() for name in ('qb', 'transmission', 'nas')}
            # An existing check must finish before another may begin.

    def view(self):
        with self.lock:
            return {**copy.deepcopy(self.values), 'checking': self.checking, 'interval_seconds': 60}

    def check(self, connection, qb_factory, nas_factory, force=False, expected_generation=None, transmission_factory=None, service=None):
        targets = (service,) if service in ('qb', 'transmission', 'nas') else ('qb', 'transmission', 'nas')
        with self.lock:
            if expected_generation is not None and expected_generation != self.generation:
                return self.view()
            if self.checking:
                return self.view()
            checked = [self.values[name]['checked_at'] for name in targets]
            ttl = 5 if force else 60
            if not service and all(checked) and time.time() - min(checked) < ttl:
                return self.view()
            self.checking = True
            generation = self.generation
        def probe(name):
            start = time.monotonic()
            try:
                if name in ('qb', 'transmission'):
                    if not getattr(connection, name + '_enabled'):
                        return name, {**self.empty(), 'status': 'disabled', 'checked_at': time.time(), 'detail': '未添加此连接'}
                    if not getattr(connection, name + '_url'):
                        return name, {**self.empty(), 'status': 'unconfigured', 'checked_at': time.time(), 'detail': '请填写下载器地址'}
                    factory = qb_factory if name == 'qb' else transmission_factory
                    qb = factory(connection)
                    try:
                        qb.client.timeout = httpx.Timeout(8, connect=5)
                        detail = qb.login()
                        if not isinstance(detail, str) or not detail.startswith('v' if name == 'qb' else 'Transmission '):
                            raise ValueError('invalid version')
                    finally:
                        qb.close()
                else:
                    if not getattr(connection, 'ssh_enabled', bool(connection.ssh_host)):
                        return name, {**self.empty(), 'status': 'disabled', 'checked_at': time.time(), 'detail': '未添加 NAS SSH 连接'}
                    if not connection.ssh_host or not connection.ssh_username:
                        return name, {**self.empty(), 'status': 'unconfigured', 'checked_at': time.time(), 'detail': '请填写 SSH 地址和用户名'}
                    with nas_factory(connection) as nas:
                        result = nas.run({'op': 'probe'}, timeout=8)
                        detail = f"SSH · Python {result['python']}"
                return name, {'status': 'online', 'checked_at': time.time(), 'latency_ms': round((time.monotonic()-start)*1000), 'detail': detail}
            except Exception as exc:
                # Avoid returning exception strings that may contain credentials/URLs.
                return name, {'status': 'offline', 'checked_at': time.time(), 'latency_ms': None,
                              **classify_error(exc)}
        try:
            with ThreadPoolExecutor(max_workers=len(targets)) as pool:
                results = list(pool.map(probe, targets))
            with self.lock:
                if generation == self.generation:
                    for name, result in results:
                        result['last_success'] = result['checked_at'] if result['status'] == 'online' else self.values[name]['last_success']
                        self.values[name] = result
        finally:
            with self.lock:
                self.checking = False
        return self.view()
