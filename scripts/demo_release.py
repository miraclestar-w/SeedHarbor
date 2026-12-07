"""Offline synthetic data for release screenshots. Never connects to any host."""
import hashlib
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    import uvicorn
    from fastapi.responses import JSONResponse
    from qbclean.desktop import configure_environment, bind_listener
    from qbclean.runtime import DataLock
    from qbclean.models import Policy
    with tempfile.TemporaryDirectory(prefix='seedharbor-public-demo-') as directory:
        configure_environment(directory)
        from qbclean import server
        def blocked(*args, **kwargs):
            raise RuntimeError('演示模式没有下载器、SSH 或在线查询连接')
        server.QBClient = server.TransmissionClient = server.NASClient = server.DownloaderFleet = server.TitleLookup = blocked
        now, gib = time.time(), 1024**3
        stations = [('mteam', 'tracker.m-team.cc'), ('chdbits', 'tracker.chdbits.co'),
                    ('hdsky', 'tracker.hdsky.me'), ('audiences', 'tracker.audiences.me'),
                    ('hdfans', 'tracker.hdfans.org'), ('carpt', 'tracker.carpt.net'),
                    ('ourbits', 'tracker.ourbits.club'), ('pter', 'tracker.pterclub.com')]
        titles = ['海岸拾光', '远山来信', '星河漫游', '冬日车站', '城市四季', '森林笔记',
                  '向海而生', '云端之旅', '夜色回响', '山河之间', '小城故事', '无声的风']
        tasks, files, disk, trackers = [], {}, [], {}
        for i, title in enumerate(titles):
            category = ['电影', '剧集', '纪录片'][i % 3]
            path = f'{category}/{title}.2025.2160p.WEB-DL.H265-DEMO.mkv'
            amount = (18 + i * 7) * gib
            disk.append(dict(path='/demo/media/' + path, size=amount, allocated=amount,
                dev=1, ino=i+1, nlink=1, mtime_ns=10, ctime_ns=10, mode=33188, kind='file'))
            for j in range(1 + i % 4):
                site, host = stations[(i + j) % len(stations)]
                ident = hashlib.sha1((str(i) + '/' + str(j)).encode()).hexdigest()
                client = 'transmission' if j == 3 else 'qb'
                if client == 'transmission':
                    ident = 'tr:' + ident
                tasks.append(dict(hash=ident, name=Path(path).name, client_id=client, save_path='/demo/media',
                    content_path='/demo/media/' + path, state='stalledUP', progress=1, size=amount,
                    uploaded=amount*(j+1)*(i%3+1), ratio=(j+1)*(i%3+1),
                    seeding_time=(50+i*13)*86400, last_activity=now-20*86400,
                    added_on=now-200*86400, completion_on=now-180*86400, category=category, tags='演示数据'))
                files[ident] = [{'name': path, 'size': amount}]
                trackers.setdefault(host, []).append(ident)
        for i, amount in enumerate((32, 18, 9)):
            disk.append(dict(path=f'/demo/media/待整理/演示残留-{i+1}.mkv', size=amount*gib,
                allocated=amount*gib, dev=1, ino=100+i, nlink=1, mtime_ns=10, ctime_ns=10, mode=33188, kind='file'))
        server.state.policy = Policy(include_cross_seed=True, scan_roots=['/demo/media'])
        server.state.snapshot = dict(captured_at=now, version='演示数据', torrents=tasks, files=files,
            trackers=[dict(id=h, host=h, hashes=ids) for h, ids in trackers.items()],
            files_complete=True, details={}, disk=dict(files=disk, errors=[], roots=['/demo/media'], excludes=[]))
        server.state.disk_cache = server.state.snapshot['disk']
        server.state.capacity = dict(scope=server.capacity_scope(), checked_at=now,
            message='演示容量 · 未连接真实设备', errors=[], volumes=[dict(dev=1, path='/demo/media',
                total=4*1024*gib, free=1650*gib, available=1600*gib, directories=['/demo/media'])])
        server.save('history-archived-totals.json', {'demo': dict(removed_tasks=48, deleted_files=21,
            removed_directories=12, estimated_reclaim=int(923.6*gib), unknown_space_records=0)})

        @server.app.middleware('http')
        async def offline_only(request, call_next):
            if request.url.path in ('/api/connection/check', '/api/connection/status'):
                values = {name: dict(status='unconfigured', checked_at=time.time(), detail='演示数据，未连接真实设备')
                          for name in ('qb', 'transmission', 'nas')}
                return JSONResponse({**values, 'checking': False, 'interval_seconds': 60})
            if request.method != 'GET' and request.url.path != '/api/resource-sites':
                return JSONResponse({'detail': '演示模式仅支持查看和筛选，不执行操作'}, status_code=403)
            return await call_next(request)
        with DataLock(directory):
            listener = bind_listener(directory)
            print('DEMO_URL=http://127.0.0.1:' + str(listener.getsockname()[1]), flush=True)
            try:
                uvicorn.Server(uvicorn.Config(server.app, access_log=False, log_level='error')).run(sockets=[listener])
            except KeyboardInterrupt:
                pass
            finally:
                listener.close()


if __name__ == '__main__':
    main()
