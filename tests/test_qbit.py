import httpx
import pytest

from qbclean.models import Connection
from qbclean.qbit import QBClient


def test_lan_whitelist_allows_saved_username_without_empty_password_login():
    qb = QBClient(Connection(qb_username="admin"))
    qb.client.close()
    requests = []
    def handle(request):
        requests.append(request)
        return httpx.Response(200, text="v4.6.4")
    qb.client = httpx.Client(base_url="http://test/", transport=httpx.MockTransport(handle))
    try:
        assert qb.login() == "v4.6.4"
        assert len(requests) == 1 and requests[0].method == "GET"
        assert requests[0].url.path == "/api/v2/app/version"
    finally:
        qb.close()


def test_overview_keeps_qb_names_tags_categories_without_tracker_credentials():
    import json
    qb = QBClient(Connection())
    qb.client.close()
    def handle(request):
        path = request.url.path
        assert request.method == 'GET'
        if path.endswith('/app/version'):
            return httpx.Response(200, text='v4.6.4')
        if path.endswith('/sync/maindata'):
            return httpx.Response(200, json={'full_update': True, 'torrents': {'a': {}},
                'tags': ['站点/麒麟', '保种', '未使用'], 'categories': {'电影': {'savePath': '/data/movie'}},
                'trackers': {'https://tracker.example/announce?passkey=private': ['a']}})
        return httpx.Response(200, json=[{'hash': 'a', 'name': 'qB 自定义显示名称', 'tags': '站点/麒麟, 保种',
            'category': '电影', 'tracker': 'https://tracker.example/announce?passkey=private', 'magnet_uri': 'private'}])
    qb.client = httpx.Client(base_url='http://test/', transport=httpx.MockTransport(handle))
    try:
        snapshot = qb.overview()
        assert snapshot['torrents'][0]['name'] == 'qB 自定义显示名称'
        assert snapshot['torrents'][0]['tags'] == '站点/麒麟, 保种'
        assert len(snapshot['qb_metadata']['tags']) == 3
        assert snapshot['qb_metadata']['categories']['电影']['savePath'] == '/data/movie'
        assert 'private' not in json.dumps(snapshot)
    finally:
        qb.close()
