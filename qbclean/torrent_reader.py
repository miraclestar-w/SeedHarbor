"""Incremental detail reads shared by supported downloaders."""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .cache import FILE_TTL, TRACKER_TTL


class TorrentReader:
    def details(self, snapshot, progress, force=False, checkpoint=None):
        now = time.time()
        tasks = snapshot["torrents"]
        result_files, result_trackers = dict(snapshot.get("files", {})), dict(snapshot.get("details", {}))
        file_times, tracker_times = dict(snapshot.get("file_checked_at", {})), dict(snapshot.get("tracker_checked_at", {}))
        errors, work = {}, []
        stats = dict(snapshot.get("sync_stats", {}))
        for t in tasks:
            h = t["hash"]
            files_needed = force or not result_files.get(h) or now - file_times.get(h, 0) >= FILE_TTL
            trackers_needed = force or h not in result_trackers or now - tracker_times.get(h, 0) >= TRACKER_TTL
            if files_needed or trackers_needed:
                work.append((h, files_needed, trackers_needed))
        stats.update(files_reused=len(tasks)-sum(f for _, f, _ in work), files_fetched=0,
                     trackers_reused=len(tasks)-sum(t for _, _, t in work), trackers_fetched=0)
        def fetch(item):
            h, files_needed, trackers_needed = item
            values, failures = {}, []
            for key, needed, reader in (("files", files_needed, self.files), ("trackers", trackers_needed, self.trackers)):
                if needed:
                    try:
                        values[key] = reader(h)
                    except Exception:
                        failures.append(key)
            return values, failures
        def publish():
            snapshot.update(files=dict(result_files), details=dict(result_trackers), detail_errors=dict(errors),
                            file_checked_at=dict(file_times), tracker_checked_at=dict(tracker_times),
                            files_complete=all(result_files.get(t["hash"]) for t in tasks), details_initialized=True,
                            sync_stats={**stats, "finished_at": time.time()})
        done = 0
        progress(0, len(work), f"复用 {stats['files_reused']} 个任务文件清单，仅补读 {len(work)} 个任务")
        with ThreadPoolExecutor(max_workers=4) as pool:
            for offset in range(0, len(work), 4):
                futures = {pool.submit(fetch, item): item[0] for item in work[offset:offset + 4]}
                for future in as_completed(futures):
                    h = futures[future]
                    values, failures = future.result()
                    for key, target, times in (("files", result_files, file_times), ("trackers", result_trackers, tracker_times)):
                        if key in values:
                            target[h] = values[key]
                            times[h] = time.time()
                            stats[key + "_fetched"] += 1
                        if key in failures:
                            target.pop(h, None)
                            times.pop(h, None)
                    if failures:
                        errors[h] = "、".join(failures) + " 读取未完成，下次重试"
                    done += 1
                    progress(done, len(work), f"补读变化任务；已复用 {stats['files_reused']} 个文件清单")
                if checkpoint and done % 512 == 0:
                    publish()
                    checkpoint(dict(snapshot))
        publish()
        return snapshot

    def read_files(self, tasks, progress):
        result, errors = {}, {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for offset in range(0, len(tasks), 4):
                futures = {pool.submit(self.files, t["hash"]): t["hash"] for t in tasks[offset:offset + 4]}
                for future in as_completed(futures):
                    h = futures[future]
                    try:
                        result[h] = future.result()
                    except Exception:
                        errors[h] = "读取文件清单失败"
                    progress(len(result) + len(errors), len(tasks), "核对当前相关任务的文件引用（不校验文件内容）")
        if errors or any(not files for files in result.values()):
            raise RuntimeError("存在未能完整读取文件清单的任务，已停止执行")
        return result

