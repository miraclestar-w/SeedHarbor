"""Portable host-side startup; file operations run on the configured SSH host."""
import ipaddress
import os
import sys
from pathlib import Path


def data_directory(*, installed=False):
    if os.environ.get('QBCLEAN_DATA'):
        return Path(os.environ['QBCLEAN_DATA']).expanduser().resolve()
    root = Path(__file__).resolve().parent.parent
    if not installed and not getattr(sys, 'frozen', False) and (root / 'pyproject.toml').exists():
        return root / '.local'
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'SeedHarbor'
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/SeedHarbor'
    return Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'seedharbor'


class DataLock:
    """One process per data directory. Never unlink the inode holding the lock."""

    def __init__(self, directory):
        self.directory, self.file = Path(directory), None

    def __enter__(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / '.instance.lock'
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        self.file = os.fdopen(fd, 'r+b')
        try:
            if os.name == 'nt':
                import msvcrt
                if path.stat().st_size == 0:
                    self.file.write(b'0')
                    self.file.flush()
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            self.file = None
            raise RuntimeError('泊种已在使用这个数据目录。请切回已打开的窗口，或退出另一个实例后重试。') from None
        return self

    def __exit__(self, *args):
        if self.file:
            if os.name == 'nt':
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            self.file.close()
            self.file = None


def settings(env=None):
    env = os.environ if env is None else env
    host = env.get('QBCLEAN_BIND', '127.0.0.1')
    port = int(env.get('QBCLEAN_PORT', '8765'))
    if not 1 <= port <= 65535:
        raise ValueError('QBCLEAN_PORT 必须在 1–65535 之间')
    if env.get('QBCLEAN_ACCESS', 'local') == 'local':
        if host != 'localhost' and not ipaddress.ip_address(host).is_loopback:
            raise ValueError('监听非本机地址必须设置 QBCLEAN_ACCESS=password 及访问密码')
    for proxy in env.get('QBCLEAN_TRUSTED_PROXIES', '').split(','):
        if proxy.strip():
            ipaddress.ip_network(proxy.strip(), strict=False)
    return {'host': host, 'port': port, 'workers': 1, 'access_log': False,
            'proxy_headers': bool(env.get('QBCLEAN_TRUSTED_PROXIES')),
            'forwarded_allow_ips': env.get('QBCLEAN_TRUSTED_PROXIES', '')}


def main():
    import uvicorn
    from .access import Access
    options = settings()
    Access()  # Fail closed before opening a listening socket.
    os.environ.setdefault('QBCLEAN_DATA', str(data_directory()))
    with DataLock(data_directory()):
        uvicorn.run('qbclean.server:app', **options)
