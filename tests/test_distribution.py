"""Distribution checks and interrupted-install recovery, without network access."""
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile

import pytest

from qbclean.credentials import KEY_FILE, STORE_FILE

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_check', ROOT / 'scripts/check_release.py')
release_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_check)


@pytest.mark.parametrize('private', ['.local/snapshot.json', 'qbclean/static/.env',
                                   'qbclean/data/id_ed25519', 'qbclean/static/__pycache__/x.pyc',
                                   '.hypothesis/examples/case',
                                   'qbclean/data/settings-import.pending.json'])
def test_distribution_rejects_private_state_and_credentials(tmp_path, private):
    path = tmp_path / 'sample.whl'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in release_check.RUNTIME | {private}:
            archive.writestr(name, '')
    with pytest.raises(ValueError, match='私人数据'):
        release_check.inspect_archive(path)


def test_distribution_requires_runtime_assets_and_accepts_complete_wheel(tmp_path):
    path = tmp_path / 'sample.whl'
    with zipfile.ZipFile(path, 'w') as archive:
        for name in release_check.RUNTIME - {'qbclean/static/icons.svg'}:
            archive.writestr(name, '')
    with pytest.raises(ValueError, match='icons.svg'):
        release_check.inspect_archive(path)
    with zipfile.ZipFile(path, 'a') as archive:
        archive.writestr('qbclean/static/icons.svg', '')
    assert release_check.inspect_archive(path) == len(release_check.RUNTIME)


def test_ui_runner_discovers_future_suites_and_rejects_empty_collection(tmp_path, monkeypatch):
    runner = load_script('test_ui', monkeypatch)
    with pytest.raises(RuntimeError, match='No frontend'):
        runner.test_files(tmp_path)
    tests = tmp_path / 'tests'
    tests.mkdir()
    for name in ('test_existing_ui.cjs', 'test_future_ui.cjs', 'fixture.cjs'):
        (tests / name).write_text('', encoding='utf-8')
    assert [p.name for p in runner.test_files(tmp_path)] == ['test_existing_ui.cjs', 'test_future_ui.cjs']


@pytest.mark.parametrize('value', [
    b'-----BEGIN ' + b'OPENSSH PRIVATE KEY-----',
    b'ghp_' + b'x' * 36,
    b'github_pat_' + b'x' * 60,
    b'https://tracker.invalid/announce?passkey=' + b'a' * 32,
])
def test_renamed_credentials_are_rejected_without_echoing_secret(tmp_path, value):
    private = 'qbclean/data/innocent.txt'
    with pytest.raises(ValueError, match='凭据特征') as error:
        release_check.inspect_content(private, value)
    assert value.decode() not in str(error.value)
    wheel = tmp_path / 'sample.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        for name in release_check.RUNTIME:
            archive.writestr(name, '')
        archive.writestr(private, value)
    with pytest.raises(ValueError, match='凭据特征'):
        release_check.inspect_archive(wheel)
    source = tmp_path / 'sample.tar.gz'
    with tarfile.open(source, 'w:gz') as archive:
        member = tarfile.TarInfo('package/' + private)
        member.size = len(value)
        archive.addfile(member, io.BytesIO(value))
    with pytest.raises(ValueError, match='凭据特征'):
        release_check.inspect_archive(source)
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    target = tmp_path / private
    target.parent.mkdir(parents=True)
    target.write_bytes(value)
    subprocess.run(['git', '-C', str(tmp_path), 'add', private], check=True)
    with pytest.raises(ValueError, match='凭据特征'):
        release_check.inspect_repository(tmp_path)


def source_archive(path, *, omit=(), executable=True, extra=None):
    with tarfile.open(path, 'w:gz') as archive:
        for name in (release_check.RUNTIME | release_check.SOURCE) - set(omit):
            item = tarfile.TarInfo('seedharbor-0.1.0/' + name)
            item.mode = 0o755 if name == 'start.sh' and executable else 0o644
            archive.addfile(item, io.BytesIO())
        if extra:
            archive.addfile(extra)


@pytest.mark.parametrize('name', [KEY_FILE, STORE_FILE, KEY_FILE.upper(), STORE_FILE.upper(),
                                f'.{KEY_FILE}.0123456789ab.tmp', f'.{STORE_FILE}.0123456789ab.tmp'])
def test_distribution_rejects_credential_paths_and_archives(tmp_path, name):
    private = 'qbclean/data/' + name
    with pytest.raises(ValueError, match='私人数据'):
        release_check.inspect_paths([private])
    wheel = tmp_path / 'sample.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        for path in release_check.RUNTIME | {private}:
            archive.writestr(path, '')
    with pytest.raises(ValueError, match='私人数据'):
        release_check.inspect_archive(wheel)
    source = tmp_path / 'seedharbor.tar.gz'
    source_archive(source, extra=tarfile.TarInfo('seedharbor-0.1.0/' + private))
    with pytest.raises(ValueError, match='私人数据'):
        release_check.inspect_archive(source)


def test_distribution_source_requires_first_use_docs_and_executable_launcher(tmp_path):
    path = tmp_path / 'seedharbor.tar.gz'
    source_archive(path, omit={'docs/QUICKSTART.md'})
    with pytest.raises(ValueError, match='QUICKSTART.md'):
        release_check.inspect_archive(path)
    source_archive(path, executable=False)
    with pytest.raises(ValueError, match='执行权限'):
        release_check.inspect_archive(path)
    source_archive(path)
    assert release_check.inspect_archive(path) == len(release_check.RUNTIME | release_check.SOURCE)


@pytest.mark.parametrize('name', [
    'AGENTS.md', 'docs/FORUM-POST.md', 'docs/PUBLISHING-KIT.md',
    'docs/personal-draft.md', 'docs/release-assets/unreviewed.png',
])
def test_distribution_source_rejects_private_notes_and_unapproved_docs(tmp_path, name):
    path = tmp_path / 'seedharbor.tar.gz'
    source_archive(path, extra=tarfile.TarInfo('seedharbor-0.1.0/' + name))
    with pytest.raises(ValueError, match='私人数据|公开清单'):
        release_check.inspect_archive(path)


def test_repository_check_ignores_local_files_but_rejects_tracked_extras(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / 'README.md').write_text('project')
    (tmp_path / 'AGENTS.md').write_text('local instructions')
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'README.md'], check=True)
    assert release_check.inspect_repository(tmp_path) == 1
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'AGENTS.md'], check=True)
    with pytest.raises(ValueError, match='私人数据'):
        release_check.inspect_repository(tmp_path)
    subprocess.run(['git', '-C', str(tmp_path), 'rm', '--cached', 'AGENTS.md'], check=True, capture_output=True)
    (tmp_path / 'publishing-notes.txt').write_text('private notes')
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'publishing-notes.txt'], check=True)
    with pytest.raises(ValueError, match='发布范围'):
        release_check.inspect_repository(tmp_path)


@pytest.mark.skipif(os.name == 'nt', reason='Creating symlinks needs optional Windows privileges')
def test_repository_rejects_symlinks_before_content_access(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / 'README.md').symlink_to(tmp_path / 'missing-private-source')
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'README.md'], check=True)
    with pytest.raises(ValueError, match='符号链接'):
        release_check.inspect_repository(tmp_path)


@pytest.mark.parametrize('kind', ['symlink', 'escaping_path'])
def test_distribution_source_rejects_links_and_escaping_paths(tmp_path, kind):
    path = tmp_path / 'seedharbor.tar.gz'
    item = tarfile.TarInfo('../outside' if kind == 'escaping_path' else 'seedharbor-0.1.0/linked')
    if kind == 'symlink':
        item.type, item.linkname = tarfile.SYMTYPE, '/private'
    source_archive(path, extra=item)
    with pytest.raises(ValueError, match='链接|不安全路径'):
        release_check.inspect_archive(path)


def test_bootstrap_retries_failed_installs_and_detects_dependency_drift(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('bootstrap', ROOT / 'scripts/bootstrap.py')
    bootstrap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bootstrap)
    versions = {'fastapi': 'locked'}
    monkeypatch.setattr(bootstrap, 'installed_versions', lambda _: dict(versions))
    stamp = tmp_path / 'stamp.json'
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, args)
    with pytest.raises(subprocess.CalledProcessError):
        bootstrap.prepare(ROOT, stamp, run=run, installer=['pip', 'install'])
    assert not stamp.exists()
    assert bootstrap.prepare(ROOT, stamp, run=run, installer=['pip', 'install'])
    assert '--require-hashes' in calls[1] and '--no-deps' in calls[2]
    assert not bootstrap.prepare(ROOT, stamp, run=run, installer=['pip', 'install'])
    assert len(calls) == 3
    versions['fastapi'] = 'changed'
    assert bootstrap.prepare(ROOT, stamp, run=run, installer=['pip', 'install'])
    assert len(calls) == 5


@pytest.mark.skipif(os.name == 'nt', reason='POSIX launcher routing')
def test_launcher_routes_to_shared_bootstrap(tmp_path):
    shutil.copy(ROOT / 'start.sh', tmp_path / 'start.sh')
    interpreter = tmp_path / '.venv/bin/python'
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text('#!/bin/sh\n[ "$1" = "scripts/bootstrap.py" ]\n')
    interpreter.chmod(0o755)
    subprocess.run(['sh', str(tmp_path / 'start.sh')], check=True, timeout=5)


def load_script(name, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('url', ['https://example.org', 'http://192.0.2.10:8765',
    'http://127.0.0.1:8765/api', 'http://user:password@localhost:8765', 'http://localhost/?token=x'])
def test_distribution_smoke_rejects_nonisolated_targets_before_network(monkeypatch, url):
    smoke = load_script('smoke_container', monkeypatch)
    monkeypatch.setattr(smoke.urllib.request, 'build_opener', lambda *args: pytest.fail('must reject before network'))
    with pytest.raises(ValueError, match='isolated loopback'):
        smoke.check_application(url, 'temporary-password')


def test_distribution_install_environment_omits_private_host_settings(monkeypatch, tmp_path):
    installer = load_script('verify_install', monkeypatch)
    for key in ('QBCLEAN_PASSWORD_FILE', 'QBCLEAN_TRUSTED_PROXIES', 'QBCLEAN_SSH_KEY', 'PYTHONPATH', 'VIRTUAL_ENV'):
        monkeypatch.setenv(key, 'private-setting')
    env = installer.isolated_environment(tmp_path, 12345)
    assert not any(value == 'private-setting' for value in env.values())
    assert env['QBCLEAN_DATA'] == str(tmp_path) and env['QBCLEAN_ACCESS'] == 'local'
    assert env['QBCLEAN_BIND'] == '127.0.0.1' and env['QBCLEAN_PORT'] == '12345'


def test_release_rejects_dirty_source_and_ignores_only_export_comment_changes(monkeypatch):
    release = load_script('prepare_release', monkeypatch)
    monkeypatch.setattr(release.subprocess, 'check_output',
                        lambda args, **kwargs: 'a'*40 if 'rev-parse' in args else ' M qbclean/server.py\n')
    with pytest.raises(ValueError, match='working tree is not clean'):
        release.release_revision()
    assert release.lock_body('# tool command a\nthing==1\n') == release.lock_body('# tool command b\nthing==1\n')
    assert release.lock_body('thing==1') != release.lock_body('thing==2')


@pytest.mark.parametrize('platform', ['darwin', 'win32'])
def test_desktop_bundle_requires_remote_workers_and_rejects_private_data(monkeypatch, tmp_path, platform):
    builder = load_script('build_desktop', monkeypatch)
    monkeypatch.setattr(builder.sys, 'platform', platform)
    bundle = tmp_path / 'SeedHarbor'
    root = bundle / ('Contents/Resources' if platform == 'darwin' else '_internal')
    for name in ('qbclean/remote.py', 'qbclean/remote_windows.py', 'qbclean/paths.py',
                 'qbclean/static/index.html', 'licenses/LICENSE', 'licenses/THIRD-PARTY-NOTICES.md',
                 'third-party-licenses/Python-LICENSE.txt', 'seedharbor-build.json',
                 'qbclean/static/updates.js'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture')
    assert builder.inspect_bundle(bundle)['bundle_contents'] == 'passed'
    private = root / 'qbclean/connection.json'
    private.write_text('{}')
    with pytest.raises(RuntimeError, match='Private data'):
        builder.inspect_bundle(bundle)
    private.unlink()
    (root / 'qbclean/paths.py').unlink()
    with pytest.raises(RuntimeError, match='Missing desktop file'):
        builder.inspect_bundle(bundle)
