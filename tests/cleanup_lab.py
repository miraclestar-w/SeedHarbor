"""Disposable cleanup lab: real temporary files, simulated downloader/SSH IO.

The application's fleet, planner, remote file operations and result journal run
unchanged. This helper never creates a network connection.
"""
import copy
import os
import threading
import time
from types import SimpleNamespace

from qbclean.remote import dispatch
from qbclean.torrent_reader import TorrentReader

A, C = 'a' * 40, 'c' * 40
B, D = 'tr:' + 'b' * 40, 'tr:' + 'd' * 40


class CleanupLab:
    def __init__(self, root):
        self.root = root.resolve()
        self.root.mkdir(parents=True)
        self.tasks, self.files, self.hosts = {}, {}, {}
        self.calls, self.writes = [], []
        self.sampled_volumes = set()
        self.fault = None
        self.failed = False
        self.offline = False
        self.entered, self.release = threading.Event(), threading.Event()
        self.release.set()
        for relative in ('series/shared.mkv', 'series/qb-only.mkv', 'series/tr-only.mkv',
                         'retire/solo.mkv', 'unused.bin'):
            path = self.root / relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes((relative.encode() + b'\n') * 512)
        self.add_task(A, 'qb', 'series', ['series/shared.mkv', 'series/qb-only.mkv'], 'keep.pt')
        self.add_task(B, 'transmission', 'series', ['series/shared.mkv', 'series/tr-only.mkv'], 'second.pt')
        self.add_task(C, 'qb', 'retire/solo.mkv', ['retire/solo.mkv'], 'retire.pt')
        self.add_task(D, 'transmission', 'retire/solo.mkv', ['retire/solo.mkv'], 'other.pt')

    def add_task(self, ident, client, content, files, host):
        now = time.time()
        base = '/downloads' if client == 'qb' else 'D:/Downloads'
        self.tasks[ident] = dict(hash=ident, name='验收 · ' + content, client_id=client,
                                save_path=base, content_path=base + '/' + content,
                                state='stalledUP', progress=1, size=8192, uploaded=1024,
                                ratio=.125, seeding_time=90 * 86400, last_activity=now - 80 * 86400,
                                added_on=now - 120 * 86400, completion_on=now - 100 * 86400)
        self.files[ident] = [{'name': name, 'size': (self.root / name).stat().st_size} for name in files]
        self.hosts[ident] = host

    @property
    def connection(self):
        return dict(qb_url='http://qb.invalid', transmission_enabled=True,
                    transmission_url='http://tr.invalid/transmission/web/',
                    ssh_host='nas.invalid', ssh_username='acceptance')

    @property
    def policy(self):
        return dict(include_cross_seed=True, path_maps=[
            {'from': '/downloads', 'to': str(self.root)},
            {'from': 'D:/Downloads', 'to': str(self.root)}])

    def check(self):
        if self.failed and self.offline:
            raise TimeoutError('simulated disconnection')

    def factory(self, key):
        lab = self

        class Downloader(TorrentReader):
            def __init__(self, *_): self.client = SimpleNamespace(timeout=None)
            def login(self): return 'v4.6.4' if key == 'qb' else 'Transmission 4.0.5'
            def infos(self):
                lab.check()
                return copy.deepcopy([t for t in lab.tasks.values() if t['client_id'] == key])
            def overview(self):
                tasks = self.infos()
                return dict(captured_at=time.time(), version=self.login(), torrents=tasks,
                            trackers=[{'id': lab.hosts[t['hash']], 'host': lab.hosts[t['hash']],
                                       'hashes': [t['hash']]} for t in tasks])
            def files(self, ident):
                lab.check()
                return copy.deepcopy(lab.files[ident])
            def trackers(self, ident):
                lab.check()
                return [{'host': lab.hosts[ident], 'status': 2, 'msg': ''}]
            def delete_tasks(self, ids):
                lab.check()
                lab.writes.append((key, list(ids)))
                lab.entered.set()
                if not lab.release.wait(5): raise TimeoutError('test did not release task removal')
                for ident in ids: lab.tasks.pop(ident, None)
                if lab.fault == key:
                    lab.failed = True
                    raise TimeoutError('simulated lost task response')
            def close(self): pass
        return Downloader

    def nas_factory(self):
        lab = self

        class NAS:
            def __init__(self, *_): pass
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def run(self, request, **kwargs):
                lab.check()
                op = request['op']
                # Even if the app constructs a bad plan, the test cannot touch
                # anything outside the isolated lab directory.
                paths = list(request.get('paths', [])) + list(request.get('roots', []))
                paths += [item['path'] for field in ('files', 'directories')
                          for item in request.get(field, [])]
                for path in paths:
                    assert os.path.commonpath([str(lab.root), path]) == str(lab.root), path
                # Capacity checks may resample the mount root of our temp files.
                # Only permit identities already returned by a prior local read.
                if op == 'space':
                    for volume in request['volumes']:
                        assert (volume['path'], volume['dev'], volume['fsid']) in lab.sampled_volumes
                lab.calls.append(op)
                if op in ('delete', 'rmdir'):
                    lab.writes.append((op, copy.deepcopy(request)))
                if op == 'delete' and lab.fault == 'partial':
                    dispatch({**request, 'files': request['files'][:1]})
                    lab.failed = True
                    raise TimeoutError('simulated partial batch response loss')
                result = dispatch(request)
                measurement = result.get('space', result)
                for volume in measurement.get('volumes', []):
                    lab.sampled_volumes.add((volume['path'], volume['dev'], volume['fsid']))
                if op == lab.fault:
                    lab.failed = True
                    raise TimeoutError('simulated lost file response')
                return result
        return NAS
