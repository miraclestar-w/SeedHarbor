import base64
import hashlib
import json
import socket
from functools import lru_cache
from pathlib import Path

import paramiko


class HostKeyUnconfirmed(paramiko.SSHException):
    pass


class PythonUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def worker_source():
    root = Path(__file__).parent
    common = (root / 'remote.py').read_text(encoding='utf-8')
    paths = (root / 'paths.py').read_text(encoding='utf-8')
    windows = (root / 'remote_windows.py').read_text(encoding='utf-8')
    return {'common': common, 'paths': paths, 'windows': windows}


# This short, fixed bootstrap works in POSIX sh, cmd.exe and PowerShell. Program
# text and every user-controlled path travel through JSON stdin, not the shell.
WORKER = "import json,sys,types,os; p=json.load(sys.stdin); n={'__name__':'seedharbor_remote'}; exec(p['common'],n); m=types.ModuleType('seedharbor_paths'); exec(p['paths'],m.__dict__); sys.modules[m.__name__]=m; exec(p['windows'],n) if os.name=='nt' else None; print(json.dumps(n['dispatch'](p['request']),ensure_ascii=True))"


def fingerprint(key):
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def inspect_host(connection):
    with socket.create_connection((connection.ssh_host, connection.ssh_port), timeout=10) as sock:
        transport = paramiko.Transport(sock)
        try:
            transport.start_client(timeout=10)
            key = transport.get_remote_server_key()
            return {"fingerprint": fingerprint(key), "algorithm": key.get_name(), "host": connection.ssh_host,
                    "port": connection.ssh_port}
        finally:
            transport.close()


class PinnedPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, expected, on_trust=None):
        self.expected = expected
        self.on_trust = on_trust

    def missing_host_key(self, client, hostname, key):
        actual = fingerprint(key)
        if not self.expected:
            if self.on_trust is not None:
                self.on_trust(actual)
                return
            raise HostKeyUnconfirmed("SSH 主机密钥尚未确认，请先测试连接以自动记录指纹")
        if actual != self.expected:
            raise HostKeyUnconfirmed("SSH 主机指纹与上次记录不一致；如确认主机已重装系统，请在 NAS 设置中重置指纹后重连")


class NASClient:
    def __init__(self, connection, *, on_trust=None):
        self.connection = connection
        self.on_trust = on_trust
        self.client = None
        self.interpreter = None

    def __enter__(self):
        c = self.connection
        if not c.ssh_host:
            raise ValueError("请先填写 NAS SSH 地址")
        if not c.ssh_username:
            raise ValueError("请先填写 NAS SSH 用户名")
        self.client = paramiko.SSHClient()
        if not c.ssh_fingerprint and self.on_trust is None:
            self.client.load_system_host_keys()
        self.client.set_missing_host_key_policy(PinnedPolicy(c.ssh_fingerprint, on_trust=self.on_trust))
        try:
            self.client.connect(c.ssh_host, port=c.ssh_port, username=c.ssh_username,
                            password=c.ssh_password or None,
                            key_filename=str(Path(c.ssh_key).expanduser()) if c.ssh_key else None,
                            allow_agent=True, look_for_keys=True, compress=True, timeout=12, auth_timeout=20, banner_timeout=15)
            self.client.get_transport().set_keepalive(20)
        except Exception:
            self.client.close()
            raise
        return self

    def __exit__(self, *_):
        if self.client:
            self.client.close()

    def run(self, request, timeout=600):
        if self.interpreter is None:
            candidates = ('python3', 'python', 'py -3') if self.connection.ssh_python == 'auto' else (self.connection.ssh_python,)
            for command in candidates:
                stdin, stdout, stderr = self.client.exec_command(command + ' -c "import sys; print(17311 if sys.version_info>=(3,11) else 0)"', timeout=min(timeout, 12))
                stdin.close()
                text = stdout.read().strip()
                stderr.read()
                if stdout.channel.recv_exit_status() == 0 and text == b'17311':
                    self.interpreter = command
                    break
            if self.interpreter is None:
                raise PythonUnavailable('SSH 设备需要可用的 Python 3.11+；Windows 可在连接设置选择 python 或 py -3')
        stdin, stdout, stderr = self.client.exec_command(self.interpreter + ' -c "' + WORKER + '"', timeout=timeout)
        stdin.write(json.dumps({**worker_source(), 'request': request}, ensure_ascii=True))
        stdin.flush()
        stdin.channel.shutdown_write()
        raw = stdout.read()
        error = stderr.read().decode(errors="replace")
        code = stdout.channel.recv_exit_status()
        if code:
            raise RuntimeError("远程文件操作失败，请确认目录、权限和 Python 环境：" + error[:300])
        try:
            data = json.loads(raw)
        except ValueError:
            raise RuntimeError("NAS 未返回有效 JSON 数据") from None
        if data.get("error"):
            raise RuntimeError(data["error"])
        return data
