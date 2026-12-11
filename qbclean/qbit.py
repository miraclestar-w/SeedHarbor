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
        main_torrents = main.get("torrents")
        if main_torrents is None:
            main_torrents = {}
        if not main.get("full_update") or not isinstance(main_torrents, dict):
            raise RuntimeError("qBittorrent 未返回完整快照，请重试")
        tasks = []
        originals = self.infos()
        if {t["hash"] for t in originals} != set(main_torrents):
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

    def pause_tasks(self, hashes):
        if not hashes or any(not re.fullmatch(r"[a-fA-F0-9]{40,64}", h) for h in hashes):
            raise ValueError("无效的任务 hash")
        # qBittorrent 5.x renamed /torrents/pause to /torrents/stop.
        r = self.client.post("api/v2/torrents/stop", data={"hashes": "|".join(hashes)})
        if r.status_code == 404:
            r = self.client.post("api/v2/torrents/pause", data={"hashes": "|".join(hashes)})
        if r.status_code != 200:
            raise RuntimeError(f"暂停 qBittorrent 任务失败：HTTP {r.status_code}")

    def export_torrent(self, h):
        if not re.fullmatch(r"[a-fA-F0-9]{40,64}", str(h or "")):
            raise ValueError("无效的任务 hash")
        r = self.client.get("api/v2/torrents/export", params={"hash": h})
        if r.status_code in (401, 403):
            raise RuntimeError("qBittorrent 需要登录，或会话已失效。")
        if r.status_code == 404:
            raise RuntimeError("当前 qBittorrent 版本不支持 /api/v2/torrents/export（需 4.5.0 及以上版本）")
        if r.status_code != 200 or not r.content:
            raise RuntimeError(f"导出种子文件失败：HTTP {r.status_code}")
        return r.content

    def raw_trackers(self, h):
        rows = self.get("torrents/trackers", {"hash": h}).json()
        urls = []
        for row in rows:
            url = str(row.get("url", "")).strip()
            if url.startswith(("http://", "https://", "udp://")):
                urls.append(url)
        return list(dict.fromkeys(urls))

    def add_torrents(self, *, urls=(), files=(), save_path='', category='', tags=(), paused=False):
        self.login()
        data = {}
        if urls:
            data['urls'] = '\n'.join(urls)
        if save_path:
            data['savepath'] = save_path
        if category:
            data['category'] = category
        clean_tags = [t.strip() for t in tags if t.strip()]
        if clean_tags:
            data['tags'] = ','.join(clean_tags)
        if paused:
            data['paused'] = 'true'
            data['stopped'] = 'true'
        uploads = [('torrents', (name, raw, 'application/x-bittorrent')) for name, raw in files]
        r = self.client.post('api/v2/torrents/add', data=data, files=uploads or None)
        if r.status_code != 200 or r.text.strip().lower() == 'fails.':
            raise RuntimeError(f'qBittorrent 添加种子失败：HTTP {r.status_code}')
        return {'added': len(urls) + len(files)}

    def update_tags(self, hashes, *, action, tags=(), old_tag='', new_tag='', category=None):
        self.login()
        if not hashes or any(not re.fullmatch(r"[a-fA-F0-9]{40,64}", h) for h in hashes):
            raise ValueError("无效的任务 hash")
        joined = "|".join(hashes)
        clean_tags = [t.strip() for t in tags if t.strip()]
        if action == 'add' and clean_tags:
            r = self.client.post('api/v2/torrents/addTags', data={'hashes': joined, 'tags': ','.join(clean_tags)})
            if r.status_code != 200:
                raise RuntimeError(f'qBittorrent 添加标签失败：HTTP {r.status_code}')
        elif action == 'remove' and clean_tags:
            r = self.client.post('api/v2/torrents/removeTags', data={'hashes': joined, 'tags': ','.join(clean_tags)})
            if r.status_code != 200:
                raise RuntimeError(f'qBittorrent 移除标签失败：HTTP {r.status_code}')
        elif action == 'replace':
            old_t, new_t = old_tag.strip(), new_tag.strip()
            if not old_t or not new_t:
                raise ValueError('请填写要替换的原标签和新标签')
            r1 = self.client.post('api/v2/torrents/removeTags', data={'hashes': joined, 'tags': old_t})
            if r1.status_code != 200:
                raise RuntimeError(f'qBittorrent 移除原标签失败：HTTP {r1.status_code}')
            r2 = self.client.post('api/v2/torrents/addTags', data={'hashes': joined, 'tags': new_t})
            if r2.status_code != 200:
                raise RuntimeError(f'qBittorrent 写入新标签失败：HTTP {r2.status_code}')
        elif action == 'set':
            # Clear existing tags on target tasks then apply the requested set.
            current = {t['hash']: t.get('tags', '') for t in self.infos() if t.get('hash') in set(hashes)}
            existing = sorted({s.strip() for raw in current.values() for s in str(raw).split(',') if s.strip()})
            if existing:
                r1 = self.client.post('api/v2/torrents/removeTags', data={'hashes': joined, 'tags': ','.join(existing)})
                if r1.status_code != 200:
                    raise RuntimeError(f'qBittorrent 清空原标签失败：HTTP {r1.status_code}')
            if clean_tags:
                r2 = self.client.post('api/v2/torrents/addTags', data={'hashes': joined, 'tags': ','.join(clean_tags)})
                if r2.status_code != 200:
                    raise RuntimeError(f'qBittorrent 设置标签失败：HTTP {r2.status_code}')
        if category is not None:
            r = self.client.post('api/v2/torrents/setCategory', data={'hashes': joined, 'category': category.strip()})
            if r.status_code != 200:
                raise RuntimeError(f'qBittorrent 修改分类失败：HTTP {r.status_code}')
        return {'updated': len(hashes)}

    def replace_tracker(self, hashes, find, replace):
        self.login()
        if not hashes or any(not re.fullmatch(r"[a-fA-F0-9]{40,64}", h) for h in hashes):
            raise ValueError("无效的任务 hash")
        if not find or find == replace:
            raise ValueError('请填写不同的查找内容与替换内容')
        updated_tasks, updated_trackers = 0, 0
        for h in hashes:
            rows = self.get('torrents/trackers', {'hash': h}).json()
            touched = False
            for row in rows:
                orig = str(row.get('url', ''))
                if not orig.startswith(('http://', 'https://', 'udp://')) or find not in orig:
                    continue
                new_url = orig.replace(find, replace)
                if new_url == orig:
                    continue
                r = self.client.post('api/v2/torrents/editTracker', data={'hash': h, 'origUrl': orig, 'newUrl': new_url})
                if r.status_code != 200:
                    raise RuntimeError(f'qBittorrent 修改 Tracker 失败：HTTP {r.status_code}')
                updated_trackers += 1
                touched = True
            if touched:
                updated_tasks += 1
        return {'updated_tasks': updated_tasks, 'updated_trackers': updated_trackers}

    def add_trackers(self, hashes, urls):
        self.login()
        if not hashes or any(not re.fullmatch(r"[a-fA-F0-9]{40,64}", h) for h in hashes):
            raise ValueError("无效的任务 hash")
        clean = [u.strip() for u in urls if u.strip()]
        if not clean:
            raise ValueError('请填写至少一个 Tracker 地址')
        for h in hashes:
            r = self.client.post('api/v2/torrents/addTrackers', data={'hash': h, 'urls': '\n'.join(clean)})
            if r.status_code != 200:
                raise RuntimeError(f'qBittorrent 添加 Tracker 失败：HTTP {r.status_code}')
        return {'updated_tasks': len(hashes), 'updated_trackers': len(hashes) * len(clean)}

    def set_location(self, hashes, location):
        self.login()
        if not hashes or any(not re.fullmatch(r"[a-fA-F0-9]{40,64}", h) for h in hashes):
            raise ValueError("无效的任务 hash")
        if not location or not location.strip():
            raise ValueError('请填写目标目录')
        r = self.client.post('api/v2/torrents/setLocation', data={'hashes': '|'.join(hashes), 'location': location.strip()})
        if r.status_code == 400:
            raise ValueError('目标目录不能为空')
        if r.status_code == 403:
            raise RuntimeError('qBittorrent 无权限写入该目标目录，请检查目录权限')
        if r.status_code == 409:
            raise RuntimeError('qBittorrent 无法创建目标目录，请检查路径是否存在或权限是否正确')
        if r.status_code != 200:
            raise RuntimeError(f'qBittorrent 移动保存目录失败：HTTP {r.status_code}')
        return {'moved': len(hashes)}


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
