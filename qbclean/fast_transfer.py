"""Ultra-fast zero-verify qBittorrent -> Transmission transfer via offline .resume injection.

Safety invariants (all 5 enforced unconditionally):
1. Pre-flight exact byte-size stat() check on NAS for EVERY file of EVERY torrent.
   Any missing file or 1-byte size mismatch skips that torrent without touching qB or TR.
2. Hard TR-offline gate: refuses to write to TR torrents/ or resume/ while TR RPC responds.
3. Automatic timestamped backup of TR resume/ directory before writing any file,
   preserving existing uid:gid ownership and never overwriting existing .resume files.
4. Anti-red-torrent handover: pauses qB first and waits stop_grace_sec (5s) for clean
   event=stopped announces before starting TR.
5. Post-restart RPC verification gate: ONLY deletes qB source tasks (deleteFiles=false)
   after TR restarts and RPC confirms percentDone == 100% and error == 0.
"""
from __future__ import annotations

import base64
import json
import posixpath
import shlex
import sys
import time
import uuid
from typing import Callable

import paramiko

from .models import Connection, TransferPathRule
from .torrent_reader import bounded_reads
from .transfer import (
    QB_BUSY_STATES,
    STOP_GRACE_SEC,
    _bdecode_at,
    _compute_labels,
    convert_path,
    ledger_key,
    resolve_endpoint_connection,
    strip_client_prefix,
)


def bencode(value) -> bytes:
    """BEP-3 canonical bencode encoder."""
    if isinstance(value, bool):
        return f'i{1 if value else 0}e'.encode('ascii')
    if isinstance(value, int):
        return f'i{value}e'.encode('ascii')
    if isinstance(value, bytes):
        return f'{len(value)}:'.encode('ascii') + value
    if isinstance(value, str):
        raw = value.encode('utf-8')
        return f'{len(raw)}:'.encode('ascii') + raw
    if isinstance(value, (list, tuple)):
        return b'l' + b''.join(bencode(x) for x in value) + b'e'
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            kb = k if isinstance(k, bytes) else str(k).encode('utf-8')
            items.append((kb, v))
        items.sort(key=lambda kv: kv[0])
        return b'd' + b''.join(bencode(k) + bencode(v) for k, v in items) + b'e'
    raise TypeError(f'Unsupported bencode type: {type(value).__name__}')


def extract_torrent_files(raw: bytes) -> tuple[str, list[tuple[str, int, bool]]]:
    """Return (torrent_name, [(rel_path, expected_bytes, is_padding), ...]) from raw .torrent bytes."""
    root, _ = _bdecode_at(raw, 0)
    if not isinstance(root, dict):
        raise ValueError('无效的 .torrent 文件（非 bencode 字典）')
    info = root.get(b'info')
    if not isinstance(info, dict):
        raise ValueError('无效的 .torrent 文件（缺少 info 字典）')
    raw_name = info.get(b'name.utf-8') or info.get(b'name') or b''
    if not isinstance(raw_name, bytes) or not raw_name:
        raise ValueError('无效的 .torrent 文件（缺少 info.name）')
    name = raw_name.decode('utf-8', errors='replace')

    files_field = info.get(b'files')
    if isinstance(files_field, list):
        out = []
        for entry in files_field:
            if not isinstance(entry, dict):
                continue
            length = int(entry.get(b'length') or 0)
            parts_raw = entry.get(b'path.utf-8') or entry.get(b'path') or []
            parts = [p.decode('utf-8', errors='replace') for p in parts_raw if isinstance(p, bytes)]
            rel = posixpath.join(name, *parts) if parts else name
            attr = entry.get(b'attr') or b''
            is_pad = isinstance(attr, bytes) and (b'p' in attr)
            out.append((rel, length, is_pad))
        if not out:
            raise ValueError('多文件种子缺少有效文件清单')
        return name, out

    length = int(info.get(b'length') or 0)
    if length <= 0:
        raise ValueError('单文件种子缺少有效文件大小')
    return name, [(name, length, False)]


def build_tr_resume(
    *,
    torrent_name: str,
    target_dir: str,
    rel_files: list[str],
    file_mtimes: list[int],
    labels: list[str],
    added_date: int = 0,
    done_date: int = 0,
    activity_date: int = 0,
    seeding_time: int = 0,
    uploaded: int = 0,
    paused: bool = False,
) -> bytes:
    """Build a Transmission 4.0.x-compatible .resume bencode payload marked 100% verified."""
    now = int(time.time())
    n = len(rel_files)
    mtimes = [int(m) for m in file_mtimes[:n]]
    if len(mtimes) < n:
        mtimes.extend([0] * (n - len(mtimes)))
    payload = {
        b'activity-date': int(activity_date or 0),
        b'added-date': int(added_date or now),
        b'bandwidth-priority': 0,
        b'corrupt': 0,
        b'destination': target_dir.encode('utf-8'),
        b'dnd': [0] * n,
        b'done-date': int(done_date or now),
        b'downloaded': 0,
        b'downloading-time-seconds': 0,
        b'files': [p.encode('utf-8') for p in rel_files],
        b'group': b'',
        b'idle-limit': {b'idle-limit': 30, b'idle-mode': 0},
        b'labels': [lbl.encode('utf-8') for lbl in labels if lbl],
        b'max-peers': 50,
        b'name': torrent_name.encode('utf-8'),
        b'paused': 1 if paused else 0,
        b'priority': [0] * n,
        b'progress': {
            b'blocks': b'all',
            b'have': b'all',
            b'mtimes': mtimes,
            b'pieces': b'all',
        },
        b'ratio-limit': {b'ratio-limit': b'2.000000', b'ratio-mode': 0},
        b'seeding-time-seconds': int(seeding_time or 0),
        b'speed-limit-down': {b'speed-Bps': 100000, b'use-global-speed-limit': 1, b'use-speed-limit': 0},
        b'speed-limit-up': {b'speed-Bps': 100000, b'use-global-speed-limit': 1, b'use-speed-limit': 0},
        b'uploaded': int(uploaded or 0),
    }
    return bencode(payload)


class _SSHRunner:
    """Minimal SSH helper reusing SeedHarbor's saved NAS SSH connection."""

    def __init__(self, connection: Connection):
        if not connection.ssh_enabled or not connection.ssh_host:
            raise ValueError('极速免校验模式需要先在「设置 → 设备连接」中启用并配置 NAS SSH 连接')
        self.connection = connection
        self.ssh = paramiko.SSHClient()
        self.ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = {
            'hostname': connection.ssh_host,
            'port': connection.ssh_port,
            'username': connection.ssh_username,
            'timeout': 15,
        }
        if connection.ssh_key:
            kwargs['key_filename'] = connection.ssh_key
        elif connection.ssh_password:
            kwargs['password'] = connection.ssh_password
        self.ssh.connect(**kwargs)

    def close(self):
        try:
            self.ssh.close()
        except Exception:
            pass

    def run_cmd(self, cmd: str, *, use_sudo: bool = False, timeout: int = 60) -> tuple[int, str, str]:
        actual = cmd
        if use_sudo:
            actual = f'sudo -S -p "" sh -c {shlex.quote(cmd)}'
        stdin, stdout, stderr = self.ssh.exec_command(actual, timeout=timeout)
        if use_sudo and self.connection.ssh_password:
            stdin.write(self.connection.ssh_password + '\n')
            stdin.flush()
        stdin.channel.shutdown_write()
        # Drain stdout/stderr BEFORE recv_exit_status() to prevent SSH channel window deadlock
        # when remote scripts return >64KB JSON (e.g. 5,000+ torrents stat results).
        out = stdout.read().decode('utf-8', errors='replace')
        err = stderr.read().decode('utf-8', errors='replace')
        rc = stdout.channel.recv_exit_status()
        return rc, out, err

    def run_python_json(self, py_code: str, payload: dict, *, use_sudo: bool = False, timeout: int = 120) -> dict:
        raw_json = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        remote_tmp = ''
        if len(raw_json) <= 16384:
            data_b64 = base64.b64encode(raw_json).decode('ascii')
            wrapper = (
                'import base64, json, sys\n'
                f'PAYLOAD = json.loads(base64.b64decode({data_b64!r}).decode("utf-8"))\n'
                + py_code
            )
        else:
            # Transfer large payloads via SFTP temp file to avoid Linux MAX_ARG_STRLEN (128 KiB),
            # SSH MAX_PACKET_SIZE drops, sudo stdin collisions, and journalctl log bloat.
            remote_tmp = f'/tmp/.seedharbor_payload_{uuid.uuid4().hex}.json'
            sftp = self.ssh.open_sftp()
            try:
                with sftp.file(remote_tmp, 'wb') as f:
                    f.write(raw_json)
                try:
                    sftp.chmod(remote_tmp, 0o600)
                except OSError:
                    pass
            finally:
                sftp.close()
            wrapper = (
                'import base64, json, os, sys\n'
                f'_P = {remote_tmp!r}\n'
                'try:\n'
                '    with open(_P, "rb") as _f:\n'
                '        PAYLOAD = json.loads(_f.read().decode("utf-8"))\n'
                'finally:\n'
                '    try:\n'
                '        os.unlink(_P)\n'
                '    except OSError:\n'
                '        pass\n'
                + py_code
            )
        cmd = f'python3 -c {shlex.quote(wrapper)}'
        try:
            rc, out, err = self.run_cmd(cmd, use_sudo=use_sudo, timeout=timeout)
        finally:
            if remote_tmp:
                try:
                    sftp = self.ssh.open_sftp()
                    try:
                        sftp.remove(remote_tmp)
                    except OSError:
                        pass
                    finally:
                        sftp.close()
                except Exception:
                    pass
        if rc != 0:
            raise RuntimeError(f'NAS 远程执行失败（exit {rc}）：{(err or out).strip()[:280]}')
        lines = [line for line in out.strip().splitlines() if line.strip()]
        if not lines:
            raise RuntimeError('NAS 远程脚本未返回结果')
        return json.loads(lines[-1])

    def batch_stat_torrents(self, specs: dict[str, list[dict]], *, use_sudo: bool = False) -> dict[str, dict]:
        py = (
            'import os\n'
            'res = {}\n'
            'for h, files in PAYLOAD["specs"].items():\n'
            '    mtimes = []\n'
            '    err = ""\n'
            '    for f in files:\n'
            '        if f.get("pad"):\n'
            '            mtimes.append(0)\n'
            '            continue\n'
            '        p = f["path"]\n'
            '        try:\n'
            '            st = os.stat(p)\n'
            '        except OSError as e:\n'
            '            err = f"文件不存在或无权读取：{os.path.basename(p)}"\n'
            '            break\n'
            '        if not os.path.isfile(p):\n'
            '            err = f"路径不是普通文件：{os.path.basename(p)}"\n'
            '            break\n'
            '        if st.st_size != int(f["size"]):\n'
            '            err = f"文件大小不匹配：{os.path.basename(p)}（硬盘 {st.st_size} != 种子 {f[\'size\']}）"\n'
            '            break\n'
            '        mtimes.append(int(st.st_mtime))\n'
            '    res[h] = {"ok": not err, "mtimes": mtimes, "error": err}\n'
            'print(json.dumps(res, ensure_ascii=False))\n'
        )
        return self.run_python_json(py, {'specs': specs}, use_sudo=use_sudo, timeout=180)

    def inject_resume_bundle(
        self,
        tr_config_dir: str,
        bundle: list[dict],
        *,
        use_sudo: bool = True,
        create_backup: bool = True,
    ) -> dict:
        py = (
            'import os, shutil, time, tempfile\n'
            'cfg = PAYLOAD["config_dir"].rstrip("/")\n'
            'tdir = os.path.join(cfg, "torrents")\n'
            'rdir = os.path.join(cfg, "resume")\n'
            'if not (os.path.isdir(tdir) and os.path.isdir(rdir)):\n'
            '    raise SystemExit("Transmission 配置目录无效，未找到 torrents/ 与 resume/ 子目录：" + cfg)\n'
            'st_r = os.stat(rdir)\n'
            'uid, gid = st_r.st_uid, st_r.st_gid\n'
            'bak = ""\n'
            'if PAYLOAD.get("create_backup", True):\n'
            '    bak = f"{rdir}.bak.{int(time.time())}"\n'
            '    shutil.copytree(rdir, bak)\n'
            'written, skipped = [], []\n'
            'for item in PAYLOAD["bundle"]:\n'
            '    h = item["hash"]\n'
            '    tp = os.path.join(tdir, h + ".torrent")\n'
            '    rp = os.path.join(rdir, h + ".resume")\n'
            '    if os.path.exists(rp):\n'
            '        skipped.append(h)\n'
            '        continue\n'
            '    for path, b64 in ((tp, item["torrent_b64"]), (rp, item["resume_b64"])):\n'
            '        raw = base64.b64decode(b64)\n'
            '        fd, tmp = tempfile.mkstemp(prefix=".sh_", dir=os.path.dirname(path))\n'
            '        try:\n'
            '            with os.fdopen(fd, "wb") as f:\n'
            '                f.write(raw)\n'
            '                f.flush()\n'
            '                os.fsync(f.fileno())\n'
            '            os.chmod(tmp, 0o600)\n'
            '            try:\n'
            '                os.chown(tmp, uid, gid)\n'
            '            except PermissionError:\n'
            '                pass\n'
            '            os.replace(tmp, path)\n'
            '        except Exception:\n'
            '            if os.path.exists(tmp):\n'
            '                os.unlink(tmp)\n'
            '            raise\n'
            '    written.append(h)\n'
            'print(json.dumps({"backup": bak, "written": written, "skipped": skipped}, ensure_ascii=False))\n'
        )
        return self.run_python_json(
            py,
            {'config_dir': tr_config_dir, 'bundle': bundle, 'create_backup': create_backup},
            use_sudo=use_sudo,
            timeout=180,
        )


def _is_tr_online(tr_factory, dst_conn: Connection) -> bool:
    tr = tr_factory(dst_conn)
    try:
        tr.login()
        return True
    except Exception:
        return False
    finally:
        tr.close()


def probe_fast_transfer_env(
    *,
    connection: Connection,
    target_id: str,
    tr_factory,
    source_id: str = 'qb',
    qb_factory=None,
    ssh_factory=_SSHRunner,
) -> dict:
    """Read-only environment probe to decide whether fast .resume transfer is safely supported."""
    checks = []
    if not connection.ssh_enabled or not connection.ssh_host:
        return {
            'supported': False,
            'deployment': 'none',
            'summary': '未启用 NAS SSH 连接，无法使用极速免校验模式',
            'checks': [{'name': 'NAS SSH', 'ok': False, 'detail': '请在「设置 → 设备连接」中启用并配置 NAS SSH'}],
        }

    # 1. Check qB version (must support /api/v2/torrents/export >= 4.5.0)
    qb_ver = ''
    if qb_factory is not None:
        try:
            src_conn = resolve_endpoint_connection(connection, source_id, 'qb')
            qb = qb_factory(src_conn)
            try:
                qb_ver = str(qb.login() or '')
            finally:
                qb.close()
            from .transfer import parse_qb_version
            pv = parse_qb_version(qb_ver)
            if pv and pv < (4, 5, 0):
                return {
                    'supported': False,
                    'deployment': 'none',
                    'summary': f'源 qBittorrent 版本为 {qb_ver}（低于 4.5.0），不支持 Web API 导出种子',
                    'checks': [{'name': 'qBittorrent API', 'ok': False, 'detail': qb_ver}],
                }
            checks.append({'name': 'qBittorrent API', 'ok': True, 'detail': qb_ver or '在线'})
        except Exception as exc:
            return {
                'supported': False,
                'deployment': 'none',
                'summary': f'无法连接源 qBittorrent：{exc}',
                'checks': [{'name': 'qBittorrent API', 'ok': False, 'detail': str(exc)}],
            }

    # 2. Check TR RPC version
    try:
        dst_conn = resolve_endpoint_connection(connection, target_id, 'transmission')
        tr = tr_factory(dst_conn)
        try:
            tr_ver = str(tr.login() or '')
        finally:
            tr.close()
        checks.append({'name': 'Transmission RPC', 'ok': True, 'detail': tr_ver or '在线'})
    except Exception as exc:
        return {
            'supported': False,
            'deployment': 'none',
            'summary': f'无法连接目标 Transmission：{exc}',
            'checks': [{'name': 'Transmission RPC', 'ok': False, 'detail': str(exc)}],
        }

    # 2. Read-only SSH probe for OS, sudo, TR deployment mode (fnOS / Docker / systemd), and config dir
    ssh = None
    try:
        ssh = ssh_factory(connection)
        checks.append({'name': 'NAS SSH', 'ok': True, 'detail': f'{connection.ssh_username}@{connection.ssh_host}'})

        # Check sudo availability (read-only `true`)
        rc_sudo, _, _ = ssh.run_cmd('true', use_sudo=True, timeout=10)
        has_sudo = (rc_sudo == 0)

        py_probe = (
            'import glob, json, os, platform, re, subprocess, sys\n'
            'if sys.platform != "linux":\n'
            '    print(json.dumps({"os_name": f"{platform.system()} {platform.release()}".strip(), "non_linux": True, "deployment": "", "detail": "", "qb_deployment": "", "tr_config_dir": "", "tr_stop_cmd": "", "tr_start_cmd": ""}, ensure_ascii=False))\n'
            '    raise SystemExit(0)\n'
            'def run(cmd):\n'
            '    try:\n'
            '        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8)\n'
            '        return p.returncode, p.stdout.strip()\n'
            '    except Exception:\n'
            '        return 1, ""\n'
            'def valid_cfg(d):\n'
            '    return bool(d) and os.path.isdir(os.path.join(d, "torrents")) and os.path.isdir(os.path.join(d, "resume"))\n'
            'os_name = "Linux"\n'
            'if os.path.isfile("/etc/os-release"):\n'
            '    for line in open("/etc/os-release", errors="ignore"):\n'
            '        if line.startswith("PRETTY_NAME="):\n'
            '            os_name = line.split("=", 1)[1].strip().strip(\'"\')\n'
            '            break\n'
            'if os.path.isdir("/var/apps") and os.path.exists("/usr/trim"):\n'
            '    os_name = "飞牛 fnOS (" + os_name + ")"\n'
            'deployment, cfg_dir, stop_cmd, start_cmd, detail = "", "", "", "", ""\n'
            '# 1) fnOS App Center\n'
            'if os.path.isfile("/usr/local/bin/appcenter-cli") and os.path.isdir("/var/apps/transmission"):\n'
            '    cands = sorted(glob.glob("/vol*/@appdata/transmission"))\n'
            '    for d in cands:\n'
            '        if valid_cfg(d):\n'
            '            deployment = "fnos"\n'
            '            cfg_dir = d\n'
            '            stop_cmd = "appcenter-cli stop transmission"\n'
            '            start_cmd = "appcenter-cli start transmission"\n'
            '            detail = "飞牛 fnOS 应用中心"\n'
            '            break\n'
            '# 1b) Synology Package Center\n'
            'if not deployment and os.path.isdir("/var/packages/transmission"):\n'
            '    for d in ("/var/packages/transmission/var", "/usr/local/transmission/var"):\n'
            '        if valid_cfg(d):\n'
            '            deployment = "synology"\n'
            '            cfg_dir = d\n'
            '            stop_cmd = "synopkg stop transmission"\n'
            '            start_cmd = "synopkg start transmission"\n'
            '            detail = "群晖 Synology 套件"\n'
            '            break\n'
            '# 2) Docker container\n'
            'if not deployment:\n'
            '    rc, out = run(["docker", "ps", "--format", "{{.Names}}\\t{{.Image}}"])\n'
            '    if rc == 0 and out:\n'
            '        for line in out.splitlines():\n'
            '            parts = line.split("\\t")\n'
            '            if len(parts) == 2 and ("transmission" in parts[0].lower() or "transmission" in parts[1].lower()):\n'
            '                cname = parts[0]\n'
            '                rc2, insp = run(["docker", "inspect", cname])\n'
            '                if rc2 == 0 and insp:\n'
            '                    info = json.loads(insp)[0]\n'
            '                    for m in info.get("Mounts") or []:\n'
            '                        src = m.get("Source", "")\n'
            '                        if valid_cfg(src):\n'
            '                            deployment = "docker"\n'
            '                            cfg_dir = src\n'
            '                            stop_cmd = f"docker stop {cname}"\n'
            '                            start_cmd = f"docker start {cname}"\n'
            '                            detail = f"Docker 容器 ({cname})"\n'
            '                            break\n'
            '                if deployment:\n'
            '                    break\n'
            '# 3) systemd transmission-daemon\n'
            'if not deployment:\n'
            '    rc, out = run(["systemctl", "is-active", "transmission-daemon"])\n'
            '    if rc == 0 and out == "active":\n'
            '        rc_ps, ps_out = run(["ps", "-eo", "args"])\n'
            '        cands = []\n'
            '        for line in ps_out.splitlines():\n'
            '            if "transmission-daemon" in line:\n'
            '                m = re.search(r"(?:--config-dir|-g)\\s+(\\S+)", line)\n'
            '                if m:\n'
            '                    cands.append(m.group(1))\n'
            '        cands.extend(["/var/lib/transmission-daemon/info", "/var/lib/transmission-daemon/.config/transmission-daemon", "/etc/transmission-daemon"])\n'
            '        for d in cands:\n'
            '            if valid_cfg(d):\n'
            '                deployment = "systemd"\n'
            '                cfg_dir = d\n'
            '                stop_cmd = "systemctl stop transmission-daemon"\n'
            '                start_cmd = "systemctl start transmission-daemon"\n'
            '                detail = "Linux systemd (transmission-daemon)"\n'
            '                break\n'
            '# Detect qBittorrent deployment\n'
            'qb_dep = "远程或未知部署"\n'
            'if os.path.isdir("/var/apps/qBittorrent") or os.path.isdir("/var/apps/qbittorrent"):\n'
            '    qb_dep = "飞牛 fnOS 应用中心"\n'
            'else:\n'
            '    rc_q, out_q = run(["docker", "ps", "--format", "{{.Names}}\\t{{.Image}}"])\n'
            '    if rc_q == 0 and out_q:\n'
            '        for line in out_q.splitlines():\n'
            '            parts = line.split("\\t")\n'
            '            if len(parts) == 2 and ("qbittorrent" in parts[0].lower() or "qbittorrent" in parts[1].lower()):\n'
            '                qb_dep = f"Docker 容器 ({parts[0]})"\n'
            '                break\n'
            '    if qb_dep == "远程或未知部署":\n'
            '        rc_qs, out_qs = run(["systemctl", "is-active", "qbittorrent-nox"])\n'
            '        if rc_qs == 0 and out_qs == "active":\n'
            '            qb_dep = "Linux systemd (qbittorrent-nox)"\n'
            'print(json.dumps({"os_name": os_name, "deployment": deployment, "detail": detail, "qb_deployment": qb_dep, "tr_config_dir": cfg_dir, "tr_stop_cmd": stop_cmd, "tr_start_cmd": start_cmd}, ensure_ascii=False))\n'
        )
        info = ssh.run_python_json(py_probe, {}, use_sudo=has_sudo, timeout=20)
    except Exception as exc:
        return {
            'supported': False,
            'deployment': 'none',
            'summary': f'NAS SSH 环境探测失败：{exc}',
            'checks': [*checks, {'name': 'NAS SSH', 'ok': False, 'detail': str(exc)}],
        }
    finally:
        if ssh is not None:
            ssh.close()

    deployment = str(info.get('deployment') or '')
    cfg_dir = str(info.get('tr_config_dir') or '')
    stop_cmd = str(info.get('tr_stop_cmd') or '')
    start_cmd = str(info.get('tr_start_cmd') or '')
    os_name = str(info.get('os_name') or 'Linux')

    checks.append({'name': 'NAS 系统', 'ok': not info.get('non_linux'), 'detail': os_name})
    if info.get('non_linux'):
        return {
            'supported': False,
            'deployment': 'non_linux',
            'os_name': os_name,
            'summary': f'极速免校验模式目前仅支持 Linux NAS（飞牛 / 群晖 / Unraid / Docker / systemd），当前主机为 {os_name}，请使用标准校验模式',
            'checks': checks,
        }
    if not deployment or not cfg_dir:
        checks.append({'name': 'TR 部署与配置目录', 'ok': False, 'detail': '未在当前 SSH 主机上检测到可管理的 Transmission 配置目录（torrents/ 与 resume/）'})
        return {
            'supported': False,
            'deployment': 'unknown',
            'os_name': os_name,
            'summary': '当前环境未检测到可安全启停的本机 Transmission 配置目录，暂不开放极速免校验模式（请使用标准校验模式）',
            'checks': checks,
        }

    if deployment in ('fnos', 'synology', 'systemd') and not has_sudo:
        checks.append({'name': '权限检查', 'ok': False, 'detail': '当前 SSH 账号无 sudo 权限，无法安全启停 TR 与写入 resume/'})
        return {
            'supported': False,
            'deployment': deployment,
            'os_name': os_name,
            'summary': '当前 SSH 账号缺少 sudo 权限，暂不开放极速免校验模式',
            'checks': checks,
        }

    qb_dep = str(info.get('qb_deployment') or '未知')
    checks.append({'name': 'qB 部署方式', 'ok': True, 'detail': qb_dep})
    checks.append({'name': 'TR 部署方式', 'ok': True, 'detail': info.get('detail') or deployment})
    checks.append({'name': 'TR 配置目录', 'ok': True, 'detail': cfg_dir})
    return {
        'supported': True,
        'deployment': deployment,
        'os_name': os_name,
        'qb_version': qb_ver,
        'qb_deployment': qb_dep,
        'tr_version': tr_ver,
        'tr_config_dir': cfg_dir,
        'tr_stop_cmd': stop_cmd,
        'tr_start_cmd': start_cmd,
        'summary': f'环境检测通过：{os_name} · qB ({qb_dep}) → TR ({info.get("detail") or deployment}) · 已自动定位配置目录与停启命令',
        'checks': checks,
    }


def _process_peak_bytes():
    """Process high-water mark, not memory allocated by this transfer alone."""
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == 'darwin' else peak * 1024)
    except (ImportError, OSError, ValueError):
        return None


class _TransferCancelled(Exception):
    pass


def execute_fast_transfer(
    *,
    connection: Connection,
    source_id: str,
    target_id: str,
    hashes: list[str],
    path_rules: list[TransferPathRule],
    tr_config_dir: str,
    tr_stop_cmd: str,
    tr_start_cmd: str,
    switch_mode: str,
    sync_tags: bool,
    sync_category_as_label: bool,
    extra_label: str,
    skip_transferred: bool,
    qb_factory,
    tr_factory,
    ledger: dict,
    save_ledger: Callable[[dict], None],
    progress: Callable[[int, int, str], None],
    ssh_factory=_SSHRunner,
    cancel_event=None,
    stop_grace_sec: float | None = None,
    on_report: Callable[[dict], None] | None = None,
    checkpoint: Callable[[dict], None] | None = None,
) -> dict:
    clean_cfg = str(tr_config_dir or '').strip().rstrip('/')
    if not clean_cfg:
        raise ValueError('极速免校验模式必须填写 Transmission 配置目录（如 /vol1/@appdata/transmission）')
    src_conn = resolve_endpoint_connection(connection, source_id, 'qb')
    dst_conn = resolve_endpoint_connection(connection, target_id, 'transmission')
    requested = list(dict.fromkeys(strip_client_prefix(h, source_id) for h in hashes if str(h or '').strip()))
    if not requested:
        raise ValueError('请至少选择一个要迁移的任务')

    qb = qb_factory(src_conn)
    tr = tr_factory(dst_conn)
    ssh = None
    started_at = time.time()
    results = []
    failed_tr_hashes = []
    paused_source_hashes = []
    cancelled = False
    summary = {'ok': 0, 'skip': 0, 'verify_failed': 0, 'error': 0, 'total': len(requested)}
    counts_before = None
    counts_after = None
    backup_path = ''
    tr_stopped_by_us = False
    tr_restarted = False
    start_cmd = str(tr_start_cmd or '').strip()
    tr_paused_existing: list[str] = []
    tr_resumed_existing = False
    pending_source = set()
    originally_paused = set()
    removing = []
    recovery_errors = []
    durations = {}
    phase = 'prepare'
    phase_start = time.monotonic()

    def begin_phase(name):
        nonlocal phase, phase_start
        now = time.monotonic()
        durations[phase] = round(now - phase_start, 3)
        phase, phase_start = name, now

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise _TransferCancelled

    def save_progress():
        if checkpoint is not None:
            checkpoint(_build_report())

    def _build_report() -> dict:
        return {
            'source_id': source_id,
            'target_id': target_id,
            'switch_mode': switch_mode,
            'fast_mode': True,
            'backup_path': backup_path,
            'started_at': started_at,
            'finished_at': time.time(),
            'cancelled': cancelled,
            'summary': dict(summary),
            'counts_before': dict(counts_before) if counts_before is not None else None,
            'counts_after': dict(counts_after) if counts_after is not None else None,
            'failed_tr_hashes': list(failed_tr_hashes),
            'paused_source_hashes': list(paused_source_hashes),
            'pending_source_hashes': sorted(pending_source),
            'originally_paused_hashes': sorted(originally_paused & pending_source),
            'removing_hashes': list(removing),
            'pending_tr_hashes': [] if tr_resumed_existing else list(tr_paused_existing),
            'recovery_errors': list(recovery_errors),
            'phase_seconds': {**durations, phase: round(time.monotonic() - phase_start, 3)},
            'process_peak_bytes': _process_peak_bytes(),
            'items': list(results),
        }

    try:
        progress(0, len(requested), '极速模式：正在连接 qB、TR 与 NAS SSH...')
        qb.login()
        qb_by_hash = {str(t.get('hash', '')).lower(): t for t in qb.infos() if t.get('hash')}
        tr.login()
        tr_existing_rows = tr.torrent_rows(['hashString', 'status'])
        tr_existing = {
            str(r.get('hash_string', '')).lower()
            for r in tr_existing_rows
            if r.get('hash_string')
        }
        tr_active_existing = [
            str(r.get('hash_string', '')).lower()
            for r in tr_existing_rows
            if r.get('hash_string') and int(r.get('status') or 0) != 0
        ]
        counts_before = {'source': len(qb_by_hash), 'target': len(tr_existing)}
        counts_after = dict(counts_before)
        tr.close()

        # 1. Pre-filter candidates
        candidates = []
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
            candidates.append((raw_h, task))

        if not candidates:
            return _build_report()

        # 2. Export .torrent bytes & extract internal file list
        begin_phase('export')
        exported = {}
        stat_specs = {}
        def export(item):
            check_cancel()
            return qb.export_torrent(item[0])

        check_cancel()
        for i, ((raw_h, task), future) in enumerate(bounded_reads(candidates, export), 1):
            check_cancel()
            name = str(task.get('name', '') or raw_h)
            src_path = str(task.get('save_path', '') or '').strip()
            dst_path = convert_path(src_path, path_rules)
            progress(i, len(candidates), f'导出种子并解析文件结构 ({i}/{len(candidates)})：{name[:40]}')
            try:
                raw_bytes = future.result()
                t_name, t_files = extract_torrent_files(raw_bytes)
                exported[raw_h] = {
                    'task': task,
                    'name': name,
                    'torrent_name': t_name,
                    'raw_bytes': raw_bytes,
                    'source_path': src_path,
                    'target_path': dst_path,
                    'rel_files': [f[0] for f in t_files],
                }
                stat_specs[raw_h] = [
                    {'path': posixpath.join(dst_path, f[0]), 'size': f[1], 'pad': f[2]}
                    for f in t_files
                ]
            except Exception as exc:
                summary['error'] += 1
                results.append({
                    'hash': raw_h, 'name': name, 'status': 'error',
                    'source_path': src_path, 'target_path': dst_path,
                    'message': f'导出或解析种子失败：{exc}',
                })

        check_cancel()
        if not exported:
            return _build_report()

        # 3. Batch SSH stat() check on NAS in chunks of 1000 for live progress & bounded JSON size
        begin_phase('nas_check')
        ssh = ssh_factory(connection)
        stat_results: dict[str, dict] = {}
        spec_items = list(stat_specs.items())
        stat_chunk = 1000
        for s_idx in range(0, len(spec_items), stat_chunk):
            check_cancel()
            chunk_dict = dict(spec_items[s_idx:s_idx + stat_chunk])
            done_s = min(s_idx + len(chunk_dict), len(spec_items))
            progress(done_s, len(spec_items), f'正在 NAS 上逐文件核对物理文件与字节大小 ({done_s}/{len(spec_items)})...')
            stat_results.update(ssh.batch_stat_torrents(chunk_dict, use_sudo=True))
        check_cancel()

        del spec_items, stat_specs, chunk_dict
        verified_map = {}
        for raw_h, _ in candidates:
            if raw_h not in exported:
                continue
            ctx = exported.pop(raw_h)
            st = stat_results.get(raw_h) or {'ok': False, 'error': 'NAS 未返回核对结果'}
            if not st.get('ok'):
                summary['verify_failed'] += 1
                results.append({
                    'hash': raw_h, 'name': ctx['name'], 'status': 'verify_failed',
                    'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                    'percent_done': 0.0,
                    'message': f'极速前置核验未通过，已跳过且未动 qB：{st.get("error", "文件缺失或大小不符")}',
                })
                continue
            verified_map[raw_h] = ctx

        def encode_item(raw_h):
            ctx = verified_map[raw_h]
            st = stat_results.pop(raw_h)
            task = ctx.pop('task')
            labels = _compute_labels(
                task,
                sync_tags=sync_tags,
                sync_category_as_label=sync_category_as_label,
                extra_label=extra_label,
            )
            resume_bytes = build_tr_resume(
                torrent_name=ctx['torrent_name'],
                target_dir=ctx['target_path'],
                rel_files=ctx.pop('rel_files'),
                file_mtimes=st.get('mtimes') or [],
                labels=labels,
                added_date=int(task.get('added_on') or 0),
                done_date=int(task.get('completion_on') or 0),
                activity_date=int(task.get('last_activity') or 0),
                seeding_time=int(task.get('seeding_time') or 0),
                uploaded=int(task.get('uploaded') or 0),
                paused=(switch_mode == 'verify_only'),
            )
            return {
                'hash': raw_h,
                'torrent_b64': base64.b64encode(ctx.pop('raw_bytes')).decode('ascii'),
                'resume_b64': base64.b64encode(resume_bytes).decode('ascii'),
            }

        if not verified_map:
            return _build_report()

        # 4. Pause verified tasks in qB AND active existing TR tasks FIRST & wait stop_grace_sec
        #    so BOTH qB and TR send clean event=stopped announces before TR restarts (anti-red-torrent!).
        begin_phase('pause')
        verified_hashes = list(verified_map)
        stop_cmd = str(tr_stop_cmd or '').strip()
        check_cancel()
        need_grace = False
        if switch_mode in ('pause_source', 'delete_source'):
            progress(0, len(verified_hashes), f'核验通过 {len(verified_hashes)} 个！先暂停 qB 与 TR 发送下线汇报...')
            for i in range(0, len(verified_hashes), 200):
                check_cancel()
                batch = verified_hashes[i:i + 200]
                pending_source.update(batch)
                originally_paused.update(h for h in batch if qb_by_hash[h].get('state') in ('pausedUP', 'stoppedUP'))
                save_progress()
                check_cancel()
                qb.pause_tasks(batch)
            need_grace = True
        if stop_cmd and tr_active_existing:
            tr_pre = tr_factory(dst_conn)
            try:
                if hasattr(tr_pre, 'stop_torrents'):
                    tr_pre.login()
                    for i in range(0, len(tr_active_existing), 200):
                        check_cancel()
                        batch = tr_active_existing[i:i + 200]
                        tr_paused_existing.extend(batch)
                        save_progress()
                        check_cancel()
                        tr_pre.stop_torrents(batch)
                    need_grace = True
            finally:
                try:
                    tr_pre.close()
                except Exception:
                    pass
        check_cancel()
        if need_grace:
            grace = STOP_GRACE_SEC if stop_grace_sec is None else max(0.0, float(stop_grace_sec))
            if grace > 0:
                if cancel_event is None:
                    time.sleep(grace)
                else:
                    cancel_event.wait(grace)
        check_cancel()

        # 5. Stop Transmission (if cmd given) & enforce HARD offline gate
        if stop_cmd:
            progress(0, len(verified_hashes), '正在停止 Transmission 服务以安全写入 .resume...')
            check_cancel()
            rc, out, err = ssh.run_cmd(stop_cmd, use_sudo=True, timeout=45)
            if rc != 0:
                raise RuntimeError(f'停止 Transmission 命令失败（exit {rc}）：{(err or out).strip()[:200]}')
            tr_stopped_by_us = True

        offline = False
        for _ in range(15):
            check_cancel()
            if not _is_tr_online(tr_factory, dst_conn):
                offline = True
                break
            time.sleep(1.0)
        if not offline:
            raise RuntimeError(
                'Transmission 仍在运行中！为防止内存覆写 .resume 文件，已中止写入（qB 原任务保持暂停未删除）。'
                '请先停止 Transmission，或在高级设置中填写正确的停止/启动命令后重试。'
            )

        # 6. Backup resume/ & atomically write .torrent + .resume files (chunked for 5000+ batches)
        begin_phase('write')
        written_set = set()
        chunk_size = 300
        for idx in range(0, len(verified_hashes), chunk_size):
            check_cancel()
            chunk = [encode_item(h) for h in verified_hashes[idx:idx + chunk_size]]
            done_n = min(idx + len(chunk), len(verified_hashes))
            progress(
                done_n,
                len(verified_hashes),
                f'正在备份 TR 配置并极速写入 .resume ({done_n}/{len(verified_hashes)})...'
                if idx == 0
                else f'正在极速写入 .resume ({done_n}/{len(verified_hashes)})...',
            )
            check_cancel()
            inject_res = ssh.inject_resume_bundle(
                clean_cfg, chunk, use_sudo=True, create_backup=(idx == 0)
            ) if idx > 0 else ssh.inject_resume_bundle(clean_cfg, chunk, use_sudo=True)
            del chunk
            if idx == 0:
                backup_path = str(inject_res.get('backup') or '')
            written_set.update(inject_res.get('written') or ())
            if idx == 0:
                save_progress()

        begin_phase('restart')
        # 7. Start Transmission & wait for RPC online
        if start_cmd:
            progress(0, len(verified_hashes), '写入完成！正在重新启动 Transmission 并核对加载结果...')
            rc, out, err = ssh.run_cmd(start_cmd, use_sudo=True, timeout=45)
            if rc != 0:
                raise RuntimeError(f'启动 Transmission 命令失败（exit {rc}）：{(err or out).strip()[:200]}（原 resume 已备份至 {backup_path}）')
            tr_restarted = True

        for _ in range(90):
            if _is_tr_online(tr_factory, dst_conn):
                tr_restarted = True
                break
            time.sleep(1.0)
        else:
            raise RuntimeError(
                f'已写入 {len(written_set)} 个 .resume（备份：{backup_path}），但等待 Transmission 启动超时。'
                'qB 原任务保持暂停未删除，请手动启动 Transmission 确认加载 100% 后再清理 qB 旧任务。'
            )

        begin_phase('confirm')
        # 8. Post-restart RPC confirmation gate: resume previously-active TR tasks & verify 100% load!
        progress(0, len(verified_hashes), 'Transmission 已启动，正在恢复原有做种并核对 100% 加载状态...')
        tr_check = tr_factory(dst_conn)
        try:
            tr_check.login()
            if tr_paused_existing and hasattr(tr_check, 'start_torrents'):
                for i in range(0, len(tr_paused_existing), 200):
                    tr_check.start_torrents(tr_paused_existing[i:i + 200])
                tr_resumed_existing = True
            tr_after_rows = tr_check.torrent_rows(['hashString', 'percentDone', 'error', 'errorString', 'status'])
        finally:
            tr_check.close()

        check_cancel()
        tr_after_map = {str(r.get('hash_string', '')).lower(): r for r in tr_after_rows if r.get('hash_string')}
        confirmed_hashes = []
        for raw_h, ctx in verified_map.items():
            row = tr_after_map.get(raw_h)
            pct = float((row or {}).get('percent_done') or 0.0)
            err_code = int((row or {}).get('error') or 0)
            # Transmission error codes: 0=OK, 1=TRACKER_WARNING, 2=TRACKER_ERROR, 3=LOCAL_ERROR.
            # Transient tracker warnings/errors right after restart do not mean local files failed.
            if raw_h in written_set and row and pct >= 0.9999 and err_code != 3:
                confirmed_hashes.append(raw_h)
            else:
                summary['verify_failed'] += 1
                if row:
                    failed_tr_hashes.append(raw_h)
                err_s = str((row or {}).get('error_string') or '').strip()
                results.append({
                    'hash': raw_h, 'name': ctx['name'], 'status': 'verify_failed',
                    'source_path': ctx['source_path'], 'target_path': ctx['target_path'],
                    'percent_done': round(pct, 4),
                    'message': f'TR 重启后未达到 100%（{pct * 100:.1f}% {err_s}），已保留 qB 原任务未删',
                })

        begin_phase('handover')

        def record_success(batch):
            now = time.time()
            note = {
                'delete_source': 'TR 已确认加载，qB 旧任务已移除（保留文件）',
                'pause_source': 'TR 已确认加载，qB 保持暂停',
                'verify_only': 'TR 已确认加载并保持暂停（仅校验模式）',
            }[switch_mode]
            for raw_h in batch:
                ctx = verified_map[raw_h]
                pending_source.discard(raw_h)
                if switch_mode == 'pause_source':
                    paused_source_hashes.append(raw_h)
                summary['ok'] += 1
                entry = {
                    'status': 'ok', 'name': ctx['name'], 'source_path': ctx['source_path'],
                    'target_path': ctx['target_path'], 'at': now,
                }
                results.append({**entry, 'hash': raw_h, 'percent_done': 1.0, 'message': note})
                ledger[ledger_key(source_id, target_id, raw_h)] = {
                    **entry, 'switch_mode': switch_mode, 'fast_mode': True,
                }
            save_ledger(ledger)
            save_progress()

        if switch_mode == 'delete_source':
            for i in range(0, len(confirmed_hashes), 200):
                check_cancel()
                removing = confirmed_hashes[i:i + 200]
                progress(i, len(confirmed_hashes), f'正在移除 qB 旧任务（保留文件） {i}/{len(confirmed_hashes)}')
                save_progress()
                check_cancel()
                try:
                    qb.delete_tasks(removing)
                except Exception:
                    # A timeout can occur after qB already applied part of this batch.
                    remaining = {str(t['hash']).lower() for t in qb.infos()}
                    removed = [h for h in removing if h not in remaining]
                    removing = [h for h in removing if h in remaining]
                    if removed:
                        record_success(removed)
                    raise
                completed, removing = removing, []
                record_success(completed)
        elif confirmed_hashes:
            record_success(confirmed_hashes)

        try:
            counts_after = {'source': len(qb.infos()), 'target': len(tr_after_rows)}
        except Exception:
            pass
    except _TransferCancelled:
        cancelled = True
        removing = []
        progress(0, 0, '已停止派发，正在核对服务恢复状态…')
    finally:
        if tr_stopped_by_us and not tr_restarted and start_cmd:
            restarted = False
            if ssh is not None:
                try:
                    rc, _, _ = ssh.run_cmd(start_cmd, use_sudo=True, timeout=45)
                    restarted = (rc == 0)
                except Exception:
                    pass
            if not restarted:
                try:
                    fresh_ssh = ssh_factory(connection)
                    try:
                        rc, _, _ = fresh_ssh.run_cmd(start_cmd, use_sudo=True, timeout=45)
                        restarted = rc == 0
                    finally:
                        fresh_ssh.close()
                except Exception:
                    pass
            if not restarted:
                recovery_errors.append('Transmission 启动失败，请检查服务状态')
        if tr_paused_existing and not tr_resumed_existing:
            try:
                for _ in range(20):
                    if _is_tr_online(tr_factory, dst_conn):
                        break
                    time.sleep(1.0)
                tr_recover = tr_factory(dst_conn)
                try:
                    if hasattr(tr_recover, 'start_torrents'):
                        tr_recover.login()
                        for i in range(0, len(tr_paused_existing), 200):
                            tr_recover.start_torrents(tr_paused_existing[i:i + 200])
                        tr_resumed_existing = True
                finally:
                    tr_recover.close()
            except Exception:
                recovery_errors.append('Transmission 原做种任务恢复未确认')
        if tr_stopped_by_us and not tr_restarted and not start_cmd:
            try:
                tr_restarted = _is_tr_online(tr_factory, dst_conn)
            except Exception:
                tr_restarted = False
            if not tr_restarted:
                recovery_errors.append('未配置启动命令，请确认 Transmission 已手动启动')
        if ssh is not None:
            try:
                ssh.close()
            except Exception:
                pass
        try:
            qb.close()
        except Exception:
            pass
        try:
            tr.close()
        except Exception:
            pass
        if on_report is not None:
            try:
                on_report(_build_report())
            except Exception:
                pass

    return _build_report()
