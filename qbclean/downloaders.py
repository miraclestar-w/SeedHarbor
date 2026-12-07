"""One view of all enabled downloaders; references never omit an offline client."""
import re
import time

from .qbit import QBClient
from .transmission import TransmissionClient, rpc_url
from .torrent_reader import TorrentReader


def source_manifest(connection):
    result = {}
    if connection.qb_enabled:
        result['qb'] = [connection.qb_url, connection.qb_username]
    if connection.transmission_enabled:
        result['transmission'] = [rpc_url(connection.transmission_url), connection.transmission_username]
    return result


class DownloaderFleet(TorrentReader):
    def __init__(self, connection, qb_factory=QBClient, transmission_factory=TransmissionClient):
        self.connection = connection
        self.clients = {}
        self.confirmed_removed = set()
        try:
            if connection.qb_enabled:
                self.clients['qb'] = qb_factory(connection)
            if connection.transmission_enabled:
                self.clients['transmission'] = transmission_factory(connection)
        except Exception:
            self.close()
            raise

    def close(self):
        for client in self.clients.values():
            client.close()

    def target(self, ident):
        key = 'transmission' if ident.startswith('tr:') else 'qb'
        raw = ident[3:] if key == 'transmission' else ident
        if not re.fullmatch(r'(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})', raw) or key not in self.clients:
            raise ValueError('任务标识或下载器已变化，请重新同步')
        return key, self.clients[key]

    def overview(self):
        # A single failure aborts the combined snapshot. Never call failed clients empty.
        parts = [(key, client.overview()) for key, client in self.clients.items()]
        result = {'captured_at': time.time(), 'version': ' · '.join(p['version'] for _, p in parts),
                  'torrents': [], 'trackers': [], 'qb_metadata': {'tags': [], 'categories': {}, 'synced_at': time.time()},
                  'files': {}, 'details': {}, 'detail_errors': {}, 'files_complete': False, 'disk': None,
                  'demo': False, 'downloaders': [], 'protected_paths': [], 'sources': source_manifest(self.connection)}
        trackers, tags = {}, set()
        for key, part in parts:
            name = 'qBittorrent' if key == 'qb' else 'Transmission'
            result['torrents'].extend({**task, 'client_id': key, 'downloader': name} for task in part['torrents'])
            result['downloaders'].append({'id': key, 'name': name, 'version': part['version'], 'tasks': len(part['torrents'])})
            result['protected_paths'].extend(part.get('protected_paths', []))
            tags.update(part.get('qb_metadata', {}).get('tags', []))
            result['qb_metadata']['categories'].update(part.get('qb_metadata', {}).get('categories', {}))
            for tracker in part.get('trackers', []):
                item = trackers.setdefault(tracker['id'], {**tracker, 'hashes': set()})
                item['hashes'].update(tracker['hashes'])
        result['trackers'] = [{**item, 'hashes': sorted(item['hashes'])} for item in trackers.values()]
        result['qb_metadata']['tags'] = sorted(tags)
        if len({t['hash'] for t in result['torrents']}) != len(result['torrents']):
            raise ValueError('下载器任务标识冲突，已停止同步')
        return result

    def infos(self):
        return [task for client in self.clients.values() for task in client.infos()]

    def files(self, ident):
        return self.target(ident)[1].files(ident)

    def trackers(self, ident):
        return self.target(ident)[1].trackers(ident)

    def delete_tasks(self, hashes):
        if not hashes:
            raise ValueError('未指定要移除的任务')
        groups = {}
        # Validate every ID before the first mutation.
        for ident in hashes:
            key, _ = self.target(ident)
            groups.setdefault(key, []).append(ident)
        for key, ids in groups.items():
            client = self.clients[key]
            client.delete_tasks(ids)
            current = {t['hash'] for t in client.infos()}
            self.confirmed_removed.update(set(ids) - current)
            if set(ids) & current:
                raise RuntimeError('部分任务尚未移除，已停止后续处理；请同步后重新审核')
