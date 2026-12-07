import hashlib
import json
import re
import time
from urllib.parse import urlsplit

import httpx

from .torrent_reader import TorrentReader


def tracker_host(url):
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def redact_message(message):
    text = re.sub(r"(?:https?|udp)://\S+", "[tracker 地址已隐藏]", str(message))
    text = re.sub(r"(?i)(passkey|token|authkey|apikey|key)\s*[=:]\s*\S+", r"\1=[已隐藏]", text)
    return re.sub(r"\b[a-fA-F0-9]{24,}\b", "[标识已隐藏]", text)[:500]


class QBClient(TorrentReader):
    def __init__(self, connection):
        self.connection = connection
        self.client = httpx.Client(
            base_url=connection.qb_url + "/", timeout=httpx.Timeout(120, connect=10),
            headers={"Referer": connection.qb_url + "/", "Origin": connection.qb_url},
            follow_redirects=False, trust_env=False,
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
        )

    def close(self):
        self.client.close()

    def get(self, path, params=None):
        response = self.client.get("api/v2/" + path, params=params)
        if response.status_code in (401, 403):
            raise RuntimeError("qBittorrent 需要登录，或会话已失效。请在连接页填写账号密码后重连。")
        if response.status_code != 200:
            raise RuntimeError(f"qBittorrent {path} 返回 HTTP {response.status_code}")
        return response

    def login(self):
        # A LAN whitelist may already authorize reads; do not submit an empty
        # password merely because the previously saved username is present.
        if not self.connection.qb_password:
            r = self.client.get("api/v2/app/version")
            if r.status_code == 200:
                return r.text.strip()
        if self.connection.qb_username:
            r = self.client.post("api/v2/auth/login", data={
                "username": self.connection.qb_username, "password": self.connection.qb_password,
            })
            if r.status_code != 200 or r.text.strip() != "Ok.":
                raise RuntimeError("qBittorrent 登录失败，请检查账号密码。")
        return self.get("app/version").text.strip()

    def infos(self):
        data = self.get("torrents/info").json()
        if not isinstance(data, list):
            raise RuntimeError("qBittorrent 未返回有效任务列表")
        return data

    def overview(self):
        version = self.login()
        # sync carries the torrent list and all tracker associations in one response.
        main = self.get("sync/maindata", {"rid": 0}).json()
        if not main.get("full_update") or not isinstance(main.get("torrents"), dict):
            raise RuntimeError("qBittorrent 未返回完整快照，请重试")
        tasks = []
        originals = self.infos()
        if {t["hash"] for t in originals} != set(main["torrents"]):
            raise RuntimeError("读取期间任务列表发生变化，请刷新后重试")
        for original in originals:
            h = original["hash"]
            t = {k: v for k, v in original.items() if k not in {"tracker", "magnet_uri"}}
            t.update(hash=h, tracker_host=tracker_host(original.get("tracker", "")), client_id='qb', downloader='qBittorrent')
            tasks.append(t)
        addresses = []
        for url, hashes in main.get("trackers", {}).items():
            host = tracker_host(url)
            if host:
                addresses.append({"id": hashlib.sha256(url.encode()).hexdigest(), "host": host, "hashes": hashes})
        return {"captured_at": time.time(), "version": version, "torrents": tasks,
                "qb_metadata": {"tags": main.get("tags", []), "categories": main.get("categories", {}), "synced_at": time.time()},
                "trackers": addresses, "files": {}, "details": {}, "detail_errors": {},
                "files_complete": False, "disk": None, "demo": False}

    def files(self, h):
        data = self.get("torrents/files", {"hash": h}).json()
        if not isinstance(data, list):
            raise RuntimeError("任务文件清单格式错误")
        return data

    def trackers(self, h):
        rows = self.get("torrents/trackers", {"hash": h}).json()
        return [{"host": tracker_host(t.get("url", "")), "status": t.get("status"),
                 "message": redact_message(t.get("msg", "")), "seeds": t.get("num_seeds"),
                 "peers": t.get("num_peers")} for t in rows if tracker_host(t.get("url", ""))]

    def delete_tasks(self, hashes):
        if not hashes or any(not re.fullmatch(r"[a-fA-F0-9]{40,64}", h) for h in hashes):
            raise ValueError("无效的任务 hash")
        # Never let qBittorrent delete data: file deletion is independently checked.
        r = self.client.post("api/v2/torrents/delete", data={"hashes": "|".join(hashes), "deleteFiles": "false"})
        if r.status_code != 200:
            raise RuntimeError(f"移除任务失败：HTTP {r.status_code}")


def task_fingerprint(tasks, *, exact_progress=False):
    """Compare task identity, paths and completion without volatile progress.

    File references include both save/download roots and partial-file variants.
    Transfer progress within an incomplete task cannot change those references.
    Completion, moving/checking states and task additions still invalidate plans.
    Exact progress is only useful for diagnostics, not cleanup consistency checks.
    """
    fields = ("hash", "save_path", "content_path", "download_path", "progress", "state", "size", "name", "added_on", "edit_date")
    # Uploading/stalled toggles are normal. Only incomplete/busy state changes affect paths.
    rows = []
    for t in tasks:
        row = {k: t.get(k) for k in fields}
        if not exact_progress:
            # Ordinary download progress does not change the declared file list.
            # Crossing completion can move files, so it must still invalidate sync.
            row["progress"] = t.get("progress", 0) >= 1
        row["state"] = t.get("state") if any(x in t.get("state", "").lower() for x in ("checking", "moving", "meta", "allocating")) else "stable"
        rows.append(row)
    return hashlib.sha256(json.dumps(sorted(rows, key=lambda r: r["hash"]), sort_keys=True).encode()).hexdigest()
