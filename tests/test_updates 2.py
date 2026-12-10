"""Update trust boundaries and rollback use only generated packages and temp data."""
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import time
from types import SimpleNamespace
import zipfile

import httpx
import pytest

from qbclean import updates as u, desktop_update as d
from test_server import context


def release(version='0.2.0', *, arch='x64', system='windows', digest=None):
    name = f'SeedHarbor-{version}-{system}-{arch}.zip'
    return {'id': 10, 'tag_name': 'v'+version, 'draft': False, 'prerelease': 'rc' in version,
            'body': 'Release notes', 'assets': [{'name': name, 'state': 'uploaded', 'size': 5,
            'digest': digest or 'sha256:'+'a'*64,
            'browser_download_url': f'{u.RELEASES_URL}/download/v{version}/{name}'}]}


def test_versions_select_release_by_version_and_channel():
    rows = [release('0.2.0rc2'), release('0.1.1'), release('0.2.0rc10')]
    assert u.select_release(rows, '0.1.0rc2', False, 'windows', 'x64')['version'] == '0.1.1'
    assert u.select_release(rows, '0.1.0rc2', True, 'windows', 'x64')['version'] == '0.2.0rc10'
    assert u.select_release([release('0.2.0rc10')], '0.2.0', True, 'windows', 'x64') is None
    assert u.select_release([release('0.2.0')], '0.2.0', True, 'windows', 'x64') is None
    rows[0]['draft'] = True
    assert u.select_release(rows[:1], '0.1.0', True, 'windows', 'x64') is None


@pytest.mark.parametrize('mutation', ['digest', 'host', 'architecture', 'size', 'duplicate'])
def test_bad_asset_can_only_be_viewed_not_installed(mutation):
    row = release()
    asset = row['assets'][0]
    if mutation == 'digest': asset['digest'] = None
    if mutation == 'host': asset['browser_download_url'] = 'https://evil.example/payload.zip'
    if mutation == 'architecture': asset['name'] = asset['name'].replace('x64', 'arm64')
    if mutation == 'size': asset['size'] = u.MAX_ARCHIVE + 1
    if mutation == 'duplicate': row['assets'].append(dict(asset))
    chosen = u.select_release([row], '0.1.0', False, 'windows', 'x64')
    assert chosen and not chosen['installable'] and not chosen['digest']


@pytest.mark.parametrize('bad', ['http://github.com/file', 'https://github.com/other/file',
    'https://release-assets.githubusercontent.com.evil.example/file',
    'https://user@release-assets.githubusercontent.com/file',
    'https://release-assets.githubusercontent.com:1234/file',
    'https://release-assets.githubusercontent.com:invalid/file', 'file:///tmp/exe'])
def test_download_redirect_allowlist(bad):
    assert not u.allowed_download_url(bad, 'https://github.com/owner/repo/releases/download/v1/app.zip')


def mock_http(monkeypatch, handler):
    original = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kw: original(transport=httpx.MockTransport(handler), **kw))


def test_private_and_rate_limited_release_is_not_reported_as_latest(monkeypatch, tmp_path):
    mock_http(monkeypatch, lambda r: httpx.Response(404))
    manager = u.UpdateManager(tmp_path)
    manager.check()
    deadline = time.monotonic()+5
    while manager.checking and time.monotonic()<deadline: time.sleep(.01)
    assert manager.status == 'error'
    assert '私有' in manager.message and '当前更新通道' not in manager.message


def test_download_checks_exact_hash_and_rejects_redirect(monkeypatch, tmp_path):
    chosen = u.select_release([release(digest='sha256:'+hashlib.sha256(b'hello').hexdigest())], '0.1.0', False, 'windows', 'x64')
    mock_http(monkeypatch, lambda r: httpx.Response(200, content=b'hello'))
    d.download(chosen, tmp_path/'good.zip', lambda *args: None)
    assert (tmp_path/'good.zip').read_bytes() == b'hello'
    chosen['digest'] = 'sha256:'+'0'*64
    with pytest.raises(ValueError, match='校验失败'):
        d.download(chosen, tmp_path/'bad.zip', lambda *args: None)


def test_redirect_is_checked_before_next_network_request(monkeypatch, tmp_path):
    requests = []
    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={'Location': 'http://127.0.0.1/private'})
    mock_http(monkeypatch, handler)
    chosen = u.select_release([release()], '0.1.0', False, 'windows', 'x64')
    with pytest.raises(ValueError, match='非官方'):
        d.download(chosen, tmp_path/'download.zip', lambda *args: None)
    assert len(requests) == 1


def archive(path, entries):
    with zipfile.ZipFile(path, 'w') as z:
        for name, body, mode in entries:
            row = zipfile.ZipInfo(name)
            # Keep hostile bytes in the fixture on Windows as well; ZipInfo's
            # constructor otherwise rewrites backslashes before we write it.
            row.filename = row.orig_filename = name
            row.external_attr = mode << 16
            z.writestr(row, body)


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'SeedHarbor/../escape',
    'SeedHarbor/a\\b', 'SeedHarbor/a:ads', 'SeedHarbor/file.', 'SeedHarbor/CON',
    'Unexpected/SeedHarbor.exe'])
def test_zip_rejects_escaping_or_windows_ambiguous_names(tmp_path, name):
    path = tmp_path/'archive.zip'
    archive(path, [(name, b'x', stat.S_IFREG|0o644)])
    with pytest.raises(ValueError):
        d.extract_archive(path, tmp_path/'out', 'windows')
    assert not (tmp_path/'escape').exists()


def test_zip_rejects_duplicate_case_names_and_symlink_escape(tmp_path):
    path = tmp_path/'archive.zip'
    archive(path, [('SeedHarbor/a', b'a', stat.S_IFREG|0o644), ('SeedHarbor/A', b'b', stat.S_IFREG|0o644)])
    with pytest.raises(ValueError, match='重复'):
        d.extract_archive(path, tmp_path/'out1', 'windows')
    archive(path, [('SeedHarbor.app/Contents/link', '../../../outside', stat.S_IFLNK|0o777)])
    with pytest.raises(ValueError, match='超出'):
        d.extract_archive(path, tmp_path/'out2', 'macos')


@pytest.mark.skipif(os.name == 'nt', reason='macOS bundle links')
def test_mac_safe_internal_symlinks_and_executable_mode_are_preserved(tmp_path):
    path = tmp_path/'archive.zip'
    archive(path, [('SeedHarbor.app/Contents/MacOS/SeedHarbor', b'app', stat.S_IFREG|0o755),
        ('SeedHarbor.app/Contents/Resources/copy', '../MacOS/SeedHarbor', stat.S_IFLNK|0o777)])
    root = d.extract_archive(path, tmp_path/'out', 'macos')
    assert (root/'Contents/Resources/copy').read_bytes() == b'app'
    assert (root/'Contents/MacOS/SeedHarbor').stat().st_mode & 0o111


def test_wrong_architecture_rejected_before_program_runs(tmp_path):
    root = tmp_path/'SeedHarbor'
    root.mkdir()
    (root/'SeedHarbor.exe').write_bytes(b'not-executed')
    u.atomic_json(root/'_internal/seedharbor-build.json', {'app_id':d.APP_ID,'version':'0.2.0','platform':'windows','arch':'arm64'})
    with pytest.raises(ValueError, match='架构'):
        d.validate_bundle(root, '0.2.0', 'windows', 'x64')


def test_changed_release_after_confirmation_never_prepares_or_executes(monkeypatch, tmp_path):
    monkeypatch.setattr(u, 'platform_key', lambda: ('windows','x64'))
    manager = u.UpdateManager(tmp_path)
    manager.version = '0.1.0'
    manager.install_callback = lambda value: pytest.fail('must not install')
    manager.release = u.select_release([release()], manager.version, False)
    manager.status = 'available'
    changed = release(); changed['assets'][0]['digest']='sha256:'+'b'*64
    monkeypatch.setattr(u, 'fetch_releases', lambda:[changed])
    monkeypatch.setattr(d, 'prepare', lambda *args: pytest.fail('must not download'))
    with pytest.raises(RuntimeError, match='变化'):
        manager.install('0.2.0', lambda *args:None)


def test_update_api_requires_token_confirmation_idle_and_desktop(context):
    server, client, headers = context
    assert client.post('/api/updates/check').status_code == 403
    assert client.get('/api/updates', headers=headers).json()['can_install'] is False
    assert client.post('/api/updates/install', headers=headers, json={'version':'0.2.0','confirmation':'下载并安装'}).status_code == 400
    server.state.updates.install_callback = lambda value: None
    server.state.job = {'status':'running','kind':'execute'}
    assert client.post('/api/updates/install', headers=headers, json={'version':'0.2.0','confirmation':'下载并安装'}).status_code == 409
    server.state.job = None
    assert client.post('/api/updates/install', headers=headers, json={'version':'0.2.0'}).status_code == 400


def test_preferences_persist_without_triggering_network(context, monkeypatch):
    server, client, headers = context
    monkeypatch.setattr(u, 'fetch_releases', lambda:pytest.fail('no automatic networking in source/server mode'))
    result = client.post('/api/updates/settings', headers=headers, json={'auto_check':False,'prereleases':False})
    assert result.status_code == 200
    manager = u.UpdateManager(server.DATA)
    manager.desktop = True
    assert not manager.public()['auto_check']
    assert not manager.public()['prereleases']


def test_trial_startup_blocks_settings_writes_and_host_checks(context, monkeypatch):
    server, client, headers = context
    server.state.shutting_down = True
    monkeypatch.setattr(server.state.connection_status, 'check', lambda *a, **kw:pytest.fail('trial must not contact hosts'))
    assert client.post('/api/connection/check', headers=headers).json()['deferred'] is True
    assert client.delete('/api/filter-presets/nonexistent', headers=headers).status_code == 409
    assert client.post('/api/updates/settings', headers=headers,
                       json={'auto_check':False,'prereleases':False}).status_code == 409
    assert not (server.DATA/'filter-presets.json').exists()


def plan_fixture(tmp_path):
    data = tmp_path/'data'; data.mkdir()
    stage = d.stage_path(data,'a'*32); stage.mkdir(parents=True)
    u.atomic_json(data/'policy.json', {'old':'kept'})
    u.atomic_json(data/'history.json', {'removed':10})
    plan = {'nonce':'a'*32,'version':'0.2.0','parent_pid':0,'previous':None,
            'fallback':str(Path(d.sys.executable).resolve())}
    u.atomic_json(data/'updates/pending.json', plan)
    return data, stage, plan


def test_interrupted_update_restores_data_and_old_pointer_only_when_no_process_is_using_it(tmp_path, monkeypatch):
    data, stage, plan = plan_fixture(tmp_path)
    d.backup_data(data,stage)
    u.atomic_json(data/'policy.json', {'new':'changed'})
    u.atomic_json(data/'new-schema.json', {'new':True})
    monkeypatch.setattr(d, 'process_alive', lambda pid:True)
    with pytest.raises(RuntimeError, match='正在安装'):
        d.recover_interrupted(data)
    assert u.read_json(data/'policy.json') == {'new':'changed'}
    monkeypatch.setattr(d, 'process_alive', lambda pid:False)
    d.recover_interrupted(data)
    assert u.read_json(data/'policy.json') == {'old':'kept'}
    assert u.read_json(data/'history.json') == {'removed':10}
    assert not (data/'new-schema.json').exists()
    assert not (data/'updates/pending.json').exists()
    assert u.read_json(data/'updates/result.json')['status'] == 'rolled_back'


def test_failed_startup_rolls_back_and_preserves_previous_data(tmp_path, monkeypatch):
    data, stage, plan = plan_fixture(tmp_path)
    monkeypatch.setattr(d, 'validate_bundle', lambda *a:None)
    monkeypatch.setattr(d, 'process_alive', lambda pid:False)
    def start_child(command):
        u.atomic_json(data/'policy.json', {'damaged':True})
        return SimpleNamespace(pid=12345,poll=lambda:1)
    monkeypatch.setattr(d, 'spawn', start_child)
    assert d.run_installer(data,plan['nonce'],launch_fallback=False) == 1
    assert u.read_json(data/'policy.json') == {'old':'kept'}
    assert u.read_json(data/'updates/result.json')['status'] == 'rolled_back'


def test_successful_startup_switches_only_after_ready(tmp_path, monkeypatch):
    data, stage, plan = plan_fixture(tmp_path);plan['digest']='sha256:'+'b'*64
    u.atomic_json(data/'updates/pending.json',plan)
    monkeypatch.setattr(d, 'validate_bundle', lambda *a:None)
    monkeypatch.setattr(d, 'process_alive', lambda pid:False)
    def start_child(command):
        assert not (data/'updates/current.json').exists()
        u.atomic_json(stage/'ready.json', {'nonce':plan['nonce'],'version':plan['version']})
        return SimpleNamespace(pid=12345,poll=lambda:None)
    monkeypatch.setattr(d, 'spawn', start_child)
    assert d.run_installer(data,plan['nonce'],launch_fallback=False) == 0
    assert u.read_json(data/'updates/current.json')['version'] == '0.2.0'
    assert not (data/'updates/pending.json').exists()
    assert u.read_json(data/'policy.json') == {'old':'kept'}


def test_atom_and_sha256sums_parsers():
    xml = b'''<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>tag:github.com,2008:Repository/1/v0.1.0rc5</id><link href="https://github.com/miraclestar-w/SeedHarbor/releases/tag/v0.1.0rc5"/></entry>
      <entry><id>tag:github.com,2008:Repository/1/v0.1.0rc4</id><link href="https://github.com/miraclestar-w/SeedHarbor/releases/tag/v0.1.0rc4"/></entry>
      <entry><id>tag:github.com,2008:Repository/1/v0.1.0</id><link href="https://github.com/miraclestar-w/SeedHarbor/releases/tag/v0.1.0"/></entry>
      <entry><id>tag:github.com,2008:Repository/1/invalid</id><link href="https://github.com/miraclestar-w/SeedHarbor/releases/tag/invalid"/></entry>
    </feed>'''
    assert u._parse_atom_versions(xml) == ['0.1.0', '0.1.0rc5']
    sums = f"{'a'*64}  SeedHarbor-0.1.0rc5-macos-x64.zip\nnot-a-hash  ignored.txt\n"
    assert u._parse_sha256sums(sums) == {'SeedHarbor-0.1.0rc5-macos-x64.zip': 'sha256:' + 'a'*64}


def test_fetch_releases_falls_back_to_atom_on_403(monkeypatch):
    class FakeResponse:
        status_code = 403
        headers = {'x-ratelimit-remaining': '0'}
        def __enter__(self): return self
        def __exit__(self, *a): return False
    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def stream(self, *a, **kw): return FakeResponse()
    monkeypatch.setattr(u.httpx, 'Client', FakeClient)
    expected = [{'id': 'atom:v0.1.0rc5', 'tag_name': 'v0.1.0rc5', 'draft': False, 'prerelease': True, 'assets': []}]
    monkeypatch.setattr(u, 'fetch_releases_via_atom', lambda cache_path=None: expected)
    assert u.fetch_releases() == expected
