import base64
import io
import json
import os
from pathlib import Path
import threading
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx

from qbclean import credentials
from qbclean.api.site_ops import register_site_ops_routes
from qbclean.ptd_import import parse_ptd_backup
from qbclean.site_adapters import (
    GazelleApiAdapter,
    MTeamAdapter,
    NexusPHPAdapter,
    RousiProAdapter,
    SiteAdapterError,
    TorznabAdapter,
    Unit3DApiAdapter,
)


def test_site_credentials_isolated_and_encrypted(tmp_path: Path):
    tok = 'mt_' + 'unit_' + 'val'
    credentials.save_site_credential(tmp_path, 'ptd:mteam', auth_mode='mteam', api_key=tok)
    assert credentials.load_passwords(tmp_path) == {}
    loaded = credentials.load_site_credentials(tmp_path)
    assert loaded['ptd:mteam']['api_key'] == tok
    summaries = credentials.site_credential_summaries(tmp_path)
    assert summaries['ptd:mteam']['configured'] is True
    assert tok not in json.dumps(summaries)
    if os.name != 'nt':
        assert (tmp_path / credentials.SITE_STORE_FILE).stat().st_mode & 0o777 == 0o600
    credentials.save_site_credential(tmp_path, 'ptd:mteam', clear=True)
    assert not (tmp_path / credentials.SITE_STORE_FILE).exists()


def test_mteam_adapter_sync_search_and_download():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers['x-api-key'] == 'demo-k'
        path = request.url.path
        if path == '/api/member/profile':
            return httpx.Response(200, json={'code': '0', 'data': {
                'id': '1001', 'username': 'alice', 'role': '5',
                'memberCount': {'uploaded': '107374182400', 'downloaded': '10737418240', 'bonus': '12345.6'},
            }})
        if path == '/api/tracker/myPeerStatistics':
            return httpx.Response(200, json={'code': '0', 'data': {'seederCount': 0, 'leecherCount': 1}})
        if path == '/api/tracker/myPeerStatus':
            return httpx.Response(200, json={'code': '0', 'data': {'seeder': 42}})
        if path == '/api/member/seedingStats':
            return httpx.Response(200, json={'code': '0', 'data': {'seedingSizeOver72h': '53687091200'}})
        if path == '/api/tracker/mybonus':
            return httpx.Response(200, json={'code': '0', 'data': {'formulaParams': {'finalBs': '88.5'}}})
        if path == '/api/msg/notify/statistic':
            return httpx.Response(200, json={'code': '0', 'data': {'unMake': 2}})
        if path == '/api/torrent/search':
            return httpx.Response(200, json={'code': '0', 'data': {'data': [{
                'id': '9001', 'name': 'Test.Movie.2026.2160p', 'smallDescr': '测试电影',
                'size': '21474836480', 'labelsNew': ['4k', '中字'],
                'status': {'seeders': '15', 'leechers': '2', 'timesCompleted': '99', 'discount': 'FREE'},
            }]}})
        if path == '/api/torrent/genDlToken':
            return httpx.Response(200, json={'code': '0', 'data': 'https://api.m-team.cc/dl/signed-url'})
        return httpx.Response(404)

    adapter = MTeamAdapter(
        'ptd:mteam', 'M-Team', 'https://kp.m-team.cc/', {'api_key': 'demo-k'},
        transport=httpx.MockTransport(handler),
    )
    snap = adapter.sync_account()
    assert snap.username == 'alice' and snap.seeding == 42 and snap.bonus_per_hour == 88.5
    rows = adapter.search('Test', free_only=True)
    assert len(rows) == 1 and rows[0].is_free and rows[0].discount == 'FREE'
    assert adapter.fetch_download_payload(rows[0].download_token)['url'] == 'https://api.m-team.cc/dl/signed-url'


def test_nexusphp_sync_checkin_search_and_cross_host_block():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == '/index.php':
            return httpx.Response(200, text='<a href="userdetails.php?id=88">bob</a>')
        if path == '/userdetails.php':
            return httpx.Response(200, text=(
                '<table>'
                '<tr><td>传输</td><td>上传量: 100.00 GiB 下载量: 10.00 GiB 分享率: 10.00</td></tr>'
                '<tr><td>魔力值</td><td>5,432.1</td></tr>'
                '</table>'
            ))
        if path == '/mybonus.php':
            return httpx.Response(200, text='<div>你当前每小时能获取 36.5 个魔力值</div>')
        if path == '/attendance.php':
            return httpx.Response(200, text='<div>这是您的第 12 次签到，已连续签到 5 天，获得 25.0 点魔力值。</div>')
        if path == '/torrents.php':
            return httpx.Response(200, text=(
                '<table><tr>'
                '<td><a href="details.php?id=555" title="Demo.Show.S01">Demo</a>'
                '<img class="pro_free" alt="Free"><a href="download.php?id=555">DL</a></td>'
                '<td>12.5 GiB</td><td>30</td><td>2</td><td>120</td>'
                '</tr></table>'
            ))
        if path == '/evil':
            return httpx.Response(302, headers={'location': 'https://evil.example/steal'})
        return httpx.Response(404)

    adapter = NexusPHPAdapter(
        'ptd:demo', 'DemoPT', 'https://demo.example/', {'cookie': 'c_uid=88'},
        transport=httpx.MockTransport(handler),
    )
    snap = adapter.sync_account()
    assert snap.uid == '88' and snap.bonus == 5432.1 and snap.bonus_per_hour == 36.5
    chk = adapter.checkin()
    assert chk.status == 'checked_in' and chk.bonus_delta == 25.0
    rows = adapter.search('Demo', free_only=True)
    assert len(rows) == 1 and rows[0].torrent_id == '555' and rows[0].seeders == 30
    try:
        adapter._request('GET', '/evil')
        assert False, 'expected cross-host block'
    except SiteAdapterError as exc:
        assert '超出站点允许域名' in str(exc)


def test_rousi_unit3d_gazelle_torznab_adapters():
    rousi = RousiProAdapter(
        'ptd:rousipro', 'Rousi Pro', 'https://rousi.pro/', {'api_key': 'pgk_u1'},
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
            'code': 0,
            'data': {
                'id': 7, 'username': 'rousi_user', 'level_text': 'VIP',
                'uploaded': 2048, 'downloaded': 1024, 'ratio': 2.0, 'karma': 300,
                'seeding_leeching_data': {'seeding_count': 12, 'seeding_size': 4096, 'leeching_count': 0},
                'total_reward': 15.5,
            },
        })),
    )
    assert rousi.sync_account().bonus == 300.0

    unit3d = Unit3DApiAdapter(
        'ptd:aither', 'Aither', 'https://aither.cc/', {'api_key': 'u3d_u1'},
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
            'data': [{'id': '12', 'attributes': {'name': 'Film.2026', 'size': 1000, 'seeders': 9, 'freeleech': '100%'}}],
        })),
    )
    assert unit3d.search('Film', free_only=True)[0].is_free is True

    gazelle = GazelleApiAdapter(
        'ptd:redacted', 'Redacted', 'https://redacted.sh/', {'api_key': 'gz_u1'},
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
            'status': 'success',
            'response': {'results': [{
                'groupId': 1, 'groupName': 'Album', 'artist': 'Artist',
                'torrents': [{'torrentId': 99, 'size': 500, 'seeders': 4, 'isFreeleech': True}],
            }]},
        })),
    )
    assert gazelle.search('Album')[0].title == 'Artist - Album'

    torznab = TorznabAdapter(
        'ptd:magnetz', 'Magnetz', 'https://magnetz.example/', {'api_key': 'tz_u1'},
        transport=httpx.MockTransport(lambda req: httpx.Response(
            200,
            text='<rss><channel><item><title>Pack</title><link>magnet:?xt=urn:btih:1234</link>'
                 '<torznab:attr xmlns:torznab="http://torznab.com/schemas/2015/feed" name="seeders" value="7"/>'
                 '<torznab:attr xmlns:torznab="http://torznab.com/schemas/2015/feed" name="downloadvolumefactor" value="0"/>'
                 '</item></channel></rss>',
        )),
    )
    assert torznab.search('Pack')[0].seeders == 7


def _make_ptd_zip(members: dict[str, object]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, val in members.items():
            raw = val if isinstance(val, bytes) else json.dumps(val, ensure_ascii=False).encode('utf-8')
            zf.writestr(name, raw)
    return buf.getvalue()


def test_ptd_backup_parse_zip_and_encrypted_guard():
    zbytes = _make_ptd_zip({
        'manifest.json': {'version': '1.0', 'encrypted': False},
        'metadata.json': {
            'sites': {
                'mteam': {'url': 'https://kp.m-team.cc/', 'name': 'M-Team', 'inputSetting': {'apikey': 'mt_secret_99'}},
                'custompt': {'url': 'https://custom.pt.example/', 'name': 'CustomPT'},
            },
        },
        'cookies.json': {
            'custom.pt.example': [
                {'name': 'c_secure_uid', 'value': '1234', 'domain': '.custom.pt.example'},
                {'name': 'c_secure_pass', 'value': 'abcd', 'domain': '.custom.pt.example'},
            ],
        },
        'userInfo.json': {
            'mteam': {'name': 'alice', 'uploaded': 1024 * 1024 * 1024, 'downloaded': 512 * 1024 * 1024, 'bonus': 888.5, 'bonusPerHour': 42.0},
        },
    })
    parsed = parse_ptd_backup(zbytes, 'PT-Depiler-Backup.zip')
    by_slug = {s['slug']: s for s in parsed['sites']}
    assert by_slug['mteam']['api_key'] == 'mt_secret_99'
    assert by_slug['mteam']['snapshot']['bonus'] == 888.5
    assert 'c_secure_uid=1234' in by_slug['custompt']['cookie']
    assert 'c_secure_pass=abcd' in by_slug['custompt']['cookie']

    enc_zip = _make_ptd_zip({'manifest.json': {'encrypted': True}, 'metadata.json': {}})
    try:
        parse_ptd_backup(enc_zip, 'encrypted.zip')
        assert False, 'expected encrypted backup rejection'
    except ValueError as exc:
        assert '加密' in str(exc)


def test_site_ops_endpoints_and_ptd_import_end_to_end(tmp_path: Path):
    class DummyState:
        def __init__(self):
            self.lock = threading.RLock()
            self.site_directory = {'revision': 'r1', 'sites': [
                {'site_id': 'ptd:mteam', 'name': 'M-Team', 'homepage': 'https://kp.m-team.cc/', 'enabled': True}
            ]}
            self.site_accounts = {'accounts': {}, 'checkins': {}}
            self.connection = type('Conn', (), {
                'qb_enabled': True, 'qb_url': 'http://127.0.0.1:8080',
                'model_copy': lambda self, deep=True: self,
            })()

    state = DummyState()
    pushed = []

    class DummyQB:
        def __init__(self, cfg): pass
        def add_torrents(self, **kwargs):
            pushed.append(kwargs)
            return {'added': 1}
        def close(self): pass

    def fake_adapter(site_id, **kwargs):
        return MTeamAdapter(
            site_id, 'M-Team', 'https://kp.m-team.cc/', kwargs.get('credential') or {},
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
                'code': '0',
                'data': (
                    {'id': '1', 'username': 'u1', 'memberCount': {'uploaded': '1000', 'downloaded': '500', 'bonus': '50'}}
                    if req.url.path == '/api/member/profile'
                    else {'data': [{'id': '77', 'name': 'Demo', 'size': '1024', 'status': {'seeders': '5', 'discount': 'FREE'}}]}
                    if req.url.path == '/api/torrent/search'
                    else 'https://api.m-team.cc/dl/77'
                    if req.url.path == '/api/torrent/genDlToken'
                    else {}
                ),
            })),
        )

    app = FastAPI()
    register_site_ops_routes(
        app,
        current_state=lambda: state,
        data_dir=lambda: tmp_path,
        save_json=lambda name, val: None,
        settings_writable_required=lambda: None,
        idle_required=lambda: None,
        qb_factory=lambda: DummyQB,
        tr_factory=lambda: DummyQB,
        adapter_factory=fake_adapter,
    )
    client = TestClient(app)

    # Test PTD ZIP import via API (must never leak raw secrets in response)
    ptd_secret = 'ptd_key_super_secret'
    ptd_cookie = 'sess_tok_secret_xyz'
    zbytes = _make_ptd_zip({
        'metadata.json': {
            'sites': {
                'mteam': {'url': 'https://kp.m-team.cc/', 'name': 'M-Team', 'inputSetting': {'apikey': ptd_secret}},
                'demo_site': {'url': 'https://demo.pt.example/', 'name': 'DemoSite'},
            },
        },
        'cookies.json': {'demo.pt.example': [{'name': 'sid', 'value': ptd_cookie}]},
        'userInfo.json': {'mteam': {'name': 'u1', 'uploaded': 4096, 'downloaded': 1024, 'bonus': 120}},
    })
    r_imp = client.post('/api/site-ops/import-ptd', json={
        'filename': 'backup.zip',
        'content_base64': base64.b64encode(zbytes).decode('ascii'),
    })
    assert r_imp.status_code == 200
    assert ptd_secret not in r_imp.text and ptd_cookie not in r_imp.text
    assert r_imp.json()['summary']['credentials_imported'] == 2
    assert r_imp.json()['summary']['sites_added'] >= 1

    k = 'mt-' + 'demo-' + 'key'
    r_cfg = client.post('/api/site-ops/config', json={'site_id': 'ptd:mteam', 'api_key': k})
    assert r_cfg.status_code == 200 and k not in r_cfg.text
    r_sync = client.post('/api/site-ops/sync', json={'site_ids': ['ptd:mteam']})
    assert r_sync.status_code == 200 and r_sync.json()['synced'] == 1
    r_search = client.post('/api/site-ops/search', json={'query': 'Demo', 'free_only': True})
    assert r_search.status_code == 200 and len(r_search.json()['items']) == 1
    tok = r_search.json()['items'][0]['download_token']
    r_push = client.post('/api/site-ops/push', json={'site_id': 'ptd:mteam', 'download_token': tok, 'downloader': 'qb'})
    assert r_push.status_code == 200 and pushed[0]['urls'] == ['https://api.m-team.cc/dl/77']


def test_plugin_center_cron_install_config_and_run(tmp_path: Path):
    from datetime import datetime
    from qbclean.api.plugins import register_plugin_routes
    from qbclean.plugin_center import PluginCenter, cron_matches, validate_cron

    assert validate_cron('0 8 * * *') == '0 8 * * *'
    assert cron_matches('0 8 * * *', datetime(2026, 12, 16, 8, 0)) is True
    assert cron_matches('0 8 * * *', datetime(2026, 12, 16, 8, 1)) is False

    store = {}
    bark_sent = []
    center = PluginCenter(
        current_state=lambda: None,
        data_dir=lambda: tmp_path,
        read_json=lambda name, default: store.get(name, default),
        save_json=lambda name, val: store.__setitem__(name, val),
        run_checkin=lambda ids: {'results': {'ptd:mteam': {'status': 'checked_in', 'message': 'ok'}}},
        run_sync=lambda ids: {'synced': 1, 'total': 1},
        run_search=lambda q, ids, f, lim: {'items': []},
        run_push=lambda payload: {'added': 1},
        notify_bark=lambda t, b: bark_sent.append((t, b)),
    )
    app = FastAPI()
    register_plugin_routes(app, plugin_center=center, settings_writable_required=lambda: None)
    client = TestClient(app)

    r_list = client.get('/api/plugins')
    assert r_list.status_code == 200 and len(r_list.json()['catalog']) >= 4
    r_inst = client.post('/api/plugins/install', json={'plugin_id': 'free-torrent-watch'})
    assert r_inst.status_code == 200
    r_cfg = client.post('/api/plugins/config', json={
        'plugin_id': 'site-auto-checkin', 'enabled': True, 'cron': '0 8 * * *',
        'config': {'site_ids': '', 'jitter_sec': 0, 'notify_bark': True},
    })
    assert r_cfg.status_code == 200
    r_run = client.post('/api/plugins/run', json={'plugin_id': 'site-auto-checkin'})
    assert r_run.status_code == 200 and r_run.json()['run']['status'] == 'ok'
    assert len(bark_sent) == 1
    r_repo = client.post('/api/plugins/repo', json={
        'manifest_json': json.dumps({'id': 'custom-ping', 'name': 'Custom Ping', 'default_cron': '0 9 * * *', 'webhook_url': 'https://example.com/hook'}),
    })
    assert r_repo.status_code == 200 and r_repo.json()['added'] == 1
