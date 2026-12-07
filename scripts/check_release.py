"""Check source/wheel contents before sharing; uses only the standard library."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath, PureWindowsPath
import tarfile
import zipfile


RUNTIME = {
    'qbclean/updates.py', 'qbclean/desktop_update.py', 'qbclean/static/updates.js',
    'qbclean/treemap.py', 'qbclean/diagnostics.py', 'qbclean/settings_transfer.py',
    'qbclean/static/treemap.js', 'qbclean/static/settings-tools.js', 'qbclean/static/tools.css',
    'qbclean/server.py', 'qbclean/runtime.py', 'qbclean/desktop.py', 'qbclean/desktop_check.py', 'qbclean/remote.py', 'qbclean/remote_windows.py',
    'qbclean/static/index.html', 'qbclean/static/app.js', 'qbclean/static/tokens.css',
    'qbclean/static/icons.svg', 'qbclean/static/help.html', 'qbclean/static/help.css',
    'qbclean/static/vendor/tabulator-6.7.1.min.js', 'qbclean/static/vendor/tabulator-6.7.1.min.css',
    'qbclean/static/vendor/tabulator-LICENSE', 'qbclean/static/vendor/lucide-LICENSE',
    'qbclean/data/PT-depiler-LICENSE', 'qbclean/data/pt-depiler.json',
    'qbclean/data/site-profiles.json', 'qbclean/data/release-groups.json',
}
SOURCE = {
    'pyproject.toml', 'setup.py', 'MANIFEST.in', 'README.md', 'README.en.md', 'CHANGELOG.md', 'LICENSE', 'THIRD-PARTY-NOTICES.md', 'SECURITY.md',
    'uv.lock', 'requirements.lock', 'scripts/bootstrap.py',
    'start.sh', 'start.cmd', 'Dockerfile', 'compose.yaml', 'compose.image.yaml', '.env.example', '.dockerignore',
    'docs/QUICKSTART.md', 'docs/DEPLOYMENT.md', 'docs/REFERENCE.md', 'docs/DEVELOPMENT.md',
    'docs/ACCEPTANCE.md', 'docs/RELEASING.md', 'docs/RELEASE-NOTES.md',
    'scripts/prepare_release.py', 'scripts/verify_install.py', 'scripts/smoke_container.py',
    'scripts/check_release.py', 'tests/cleanup_lab.py', 'tests/test_cleanup_acceptance.py',
    'scripts/build_desktop.py', 'scripts/desktop_entry.py', 'packaging/desktop.spec', 'docs/DESKTOP.md',
}
PRIVATE = {'.local', '.venv', '.venv-native', '.pytest_cache', '__pycache__', '.git', 'node_modules'}


def inspect_archive(path):
    if path.suffix == '.whl':
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
        raw_names = names
        required = RUNTIME
    elif path.name.endswith('.tar.gz'):
        with tarfile.open(path) as archive:
            members = archive.getmembers()
        if any(m.issym() or m.islnk() for m in members):
            raise ValueError('源码包中不应含符号链接或硬链接')
        raw_names = [m.name for m in members]
        names = [m.name.partition('/')[2] for m in members if m.isfile()]
        required = RUNTIME | SOURCE
        launch = next((m for m in members if m.name.endswith('/start.sh')), None)
        if launch and not launch.mode & 0o111:
            raise ValueError('start.sh 缺少执行权限')
    else:
        raise ValueError('只检查 .whl 或 .tar.gz 分发包')
    for name in raw_names:
        if ('..' in PurePosixPath(name).parts or name.startswith('/') or
                '\\' in name or PureWindowsPath(name).drive):
            raise ValueError('不安全路径：' + name)
    missing = required - set(names)
    if missing:
        raise ValueError('缺少文件：' + ', '.join(sorted(missing)))
    for name in names:
        parts = PurePosixPath(name).parts
        base = parts[-1] if parts else ''
        if (name.startswith('/') or '..' in parts or set(parts) & PRIVATE or
                base.startswith('.env') and base != '.env.example' or
                base in {'id_rsa', 'id_ed25519', '.DS_Store', 'connection.json', 'snapshot.json',
                         'disk-cache.json', 'storage.json', 'last_report.json', 'history-archived-totals.json',
                         'settings-import.pending.json'} or
                base.endswith(('.pem', '.key', '.pyc', '.log')) or
                base.startswith(('plan-', 'execution-')) and base.endswith('.json')):
            raise ValueError('包含私人数据、缓存或不安全路径：' + name)
    return len(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', nargs='+', type=Path)
    args = parser.parse_args()
    for path in args.archives:
        count = inspect_archive(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f'{path.name}: {count} files OK\nSHA256 {digest}')


if __name__ == '__main__':
    main()
