"""Build native macOS/Windows desktop candidate. Does not sign, upload or publish."""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
import zipfile

from prepare_release import release_revision

ROOT = Path(__file__).resolve().parents[1]


def inspect_bundle(app):
    """Check public resources and license notices in the actual frozen layout."""
    root = app / ('Contents/Resources' if sys.platform == 'darwin' else '_internal')
    required = ['qbclean/remote.py', 'qbclean/remote_windows.py', 'qbclean/paths.py',
                'qbclean/static/index.html', 'licenses/LICENSE',
                'licenses/THIRD-PARTY-NOTICES.md', 'third-party-licenses/Python-LICENSE.txt']
    for name in required:
        if not (root / name).is_file():
            raise RuntimeError('Missing desktop file: ' + name)
    forbidden = {'.local', '.venv', '.venv-native', '.git', '.env', 'connection.json',
                 'snapshot.json', 'disk-cache.json', 'storage.json', 'last_report.json',
                 'id_rsa', 'id_ed25519', 'settings-import.pending.json'}
    count = 0
    for path in app.rglob('*'):
        if path.name in forbidden or path.name.startswith(('plan-', 'execution-')) and path.suffix == '.json':
            raise RuntimeError('Private data in desktop bundle: ' + str(path.relative_to(app)))
        count += path.is_file()
    return {'status': 'passed', 'bundle_contents': 'passed', 'files': count, 'licenses': 'included'}


def collect_licenses(destination):
    from packaging.requirements import Requirement
    destination.mkdir(parents=True, exist_ok=True)
    queue, seen = ['seedharbor', 'pywebview', 'pyinstaller'], set()
    while queue:
        name = queue.pop()
        dist = metadata.distribution(name)
        name = dist.metadata['Name']
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        folder = destination / (name + '-' + dist.version)
        folder.mkdir(exist_ok=True)
        (folder / 'METADATA.txt').write_text(dist.read_text('METADATA') or '', encoding='utf-8')
        for entry in dist.files or []:
            base = Path(str(entry)).name.lower()
            if any(word in base for word in ('license', 'copying', 'copyright', 'notice')):
                source = Path(dist.locate_file(entry))
                if source.is_file() and source.stat().st_size < 2 * 1024 * 1024:
                    target = folder / str(entry).replace('/', '_').replace('\\', '_')
                    shutil.copy2(source, target)
        for value in dist.requires or []:
            req = Requirement(value)
            if req.marker is None or req.marker.evaluate({'extra': ''}):
                queue.append(req.name)
    python_license = next((p for root in (Path(sys.base_prefix), Path(sysconfig.get_path('stdlib')))
        for p in (root / 'LICENSE.txt', root / 'LICENSE') if p.is_file()), None)
    if python_license is None:
        raise RuntimeError('Cannot find the bundled Python license')
    shutil.copy2(python_license, destination / 'Python-LICENSE.txt')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist/desktop')
    parser.add_argument('--native-smoke', action='store_true', help='Open and exercise the packaged native window')
    parser.add_argument('--allow-dirty', action='store_true', help='Development dry run only; marks the result unsuitable for release')
    args = parser.parse_args()
    if sys.platform not in ('darwin', 'win32'):
        parser.error('Build on macOS or Windows; cross compilation is not supported')
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        parser.error('Choose an empty output directory; previous packages are not overwritten')
    revision = (subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
                if args.allow_dirty else release_revision())
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    machine = platform.machine().lower()
    arch = {'amd64': 'x64', 'x86_64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(machine)
    if not arch:
        parser.error('Unsupported CPU: ' + machine)
    from PIL import Image
    icon_dir = ROOT / 'build/desktop-icons'
    icon_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(ROOT / 'qbclean/static/brand/logo-128.png') as icon:
        icon.convert('RGBA').resize((256, 256), Image.Resampling.LANCZOS).save(icon_dir / 'app.ico')
        if sys.platform == 'darwin':
            icon.convert('RGBA').resize((1024, 1024), Image.Resampling.LANCZOS).save(icon_dir / 'app.icns')
    with tempfile.TemporaryDirectory(prefix='seedharbor-licenses-') as license_temp:
        staged = Path(license_temp) / 'licenses'
        collect_licenses(staged)
        collected = ROOT / 'build/desktop-licenses'
        if collected.exists():
            shutil.rmtree(collected)
        shutil.copytree(staged, collected)
    with tempfile.TemporaryDirectory(prefix='seedharbor-package-') as name:
        temp = Path(name)
        dest = temp / 'dist'
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
            '--distpath', str(dest), '--workpath', str(ROOT / 'build/desktop'),
            str(ROOT / 'packaging/desktop.spec')], cwd=ROOT, check=True)
        app = dest / ('SeedHarbor.app' if sys.platform == 'darwin' else 'SeedHarbor')
        executable = app / ('Contents/MacOS/SeedHarbor' if sys.platform == 'darwin' else 'SeedHarbor.exe')
        results = [inspect_bundle(app)]
        env = {k: v for k, v in os.environ.items() if not k.startswith(('QBCLEAN_', 'SEEDHARBOR_', 'PYTHON', 'UV_')) and k != 'VIRTUAL_ENV'}
        env['PYTHONUTF8'] = '1'
        for mode in ['backend-test'] + (['smoke-test'] if args.native_smoke else []):
            report = temp / (mode + '.json')
            print('Checking packaged ' + mode, flush=True)
            try:
                process = subprocess.run([str(executable), '--' + mode, str(report)], cwd=temp, env=env, timeout=150)
            except subprocess.TimeoutExpired:
                for path in (report, report.with_suffix('.log')):
                    if path.exists():
                        print(path.read_text(encoding='utf-8')[-12000:], flush=True)
                raise
            if process.returncode:
                if report.exists():
                    print(report.read_text(encoding='utf-8'), flush=True)
                process.check_returncode()
            result = json.loads(report.read_text(encoding='utf-8'))
            if result.get('status') != 'passed':
                raise RuntimeError('Packaged application check failed')
            results.append(result)
        target = 'macos' if sys.platform == 'darwin' else 'windows'
        stem = f'SeedHarbor-{version}-{target}-{arch}'
        archive = temp / (stem + '.zip')
        if sys.platform == 'darwin':
            subprocess.run(['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(app), str(archive)], check=True)
        else:
            with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
                for path in sorted(app.rglob('*')):
                    if path.is_file():
                        z.write(path, path.relative_to(dest).as_posix())
        if not args.allow_dirty and release_revision() != revision:
            raise RuntimeError('Source revision changed during desktop verification; no package was saved')
        report = {'version': version, 'platform': target, 'arch': arch,
            'commit': revision, 'working_tree_clean': not args.allow_dirty,
            'development_dry_run': args.allow_dirty,
            'signed': False, 'published': False, 'checks': results}
        output.mkdir(parents=True, exist_ok=True)
        shutil.copy2(archive, output / archive.name)
        (output / (stem + '-report.json')).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        (output / (stem + '-SHA256SUMS')).write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
