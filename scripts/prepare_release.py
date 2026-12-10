"""Test, build and verify a local release candidate. Never pushes or publishes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET

from check_release import inspect_archive
from verify_install import verify_install
from test_ui import test_files

ROOT = Path(__file__).resolve().parents[1]
WINDOWS_TESTS = [
    'access', 'paths', 'windows_remote', 'qbit', 'transmission', 'cache', 'engine', 'server',
    'sites', 'site_profiles', 'qb_labels', 'connection_status', 'results', 'results_integration',
    'treemap', 'settings_transfer', 'diagnostics', 'distribution', 'desktop', 'updates', 'test_isolation',
    'properties', 'property_boundaries', 'property_native', 'bounded_invariants', 'performance_regressions',
]


def lock_body(text):
    return '\n'.join(line for line in text.splitlines() if not line.startswith('#')).strip()


def release_revision():
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    status = subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=all'], cwd=ROOT, text=True)
    if status.strip():
        raise ValueError('Commit the reviewed changes before preparing a release; the working tree is not clean')
    return commit


def prepare(output=None):
    version = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
    output = (output or ROOT / 'dist' / version).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError(f'Output directory is not empty: {output}; choose another --output or move the previous candidate')
    for tool in ('uv', 'node', 'git'):
        if not shutil.which(tool):
            raise RuntimeError(f'{tool} is required')
    revision = release_revision()
    if f'SeedHarbor {version}' not in (ROOT / 'docs/RELEASE-NOTES.md').read_text(encoding='utf-8').splitlines()[0]:
        raise ValueError('Release notes must use the current project version')
    steps = []
    started = time.time()
    with tempfile.TemporaryDirectory(prefix='seedharbor-release-') as name:
        temp = Path(name)
        package_dir = temp / 'packages'
        package_dir.mkdir()
        # Isolate dependencies and application state; do not reuse the running app's venv.
        env = {k: v for k, v in os.environ.items() if not k.startswith(('QBCLEAN_', 'PYTHON')) and k != 'VIRTUAL_ENV'}
        env.update(PYTHONUTF8='1', QBCLEAN_DATA=str(temp / 'empty-data'), QBCLEAN_ACCESS='local',
                   UV_PROJECT_ENVIRONMENT=str(temp / 'test-environment'))
        def run(label, args, *, cwd=ROOT):
            print(f'[{len(steps)+1}] {label}', flush=True)
            before = time.monotonic()
            subprocess.run(args, cwd=cwd, env=env, check=True, timeout=600)
            steps.append({'name': label, 'seconds': round(time.monotonic()-before, 2), 'status': 'passed'})

        run('Dependency lock consistency', ['uv', 'lock', '--check'])
        export = temp / 'requirements.lock'
        run('Export dependency hashes', ['uv', 'export', '--locked', '--no-dev', '--no-emit-project',
            '--format', 'requirements-txt', '--output-file', str(export), '--quiet'])
        if lock_body(export.read_text(encoding='utf-8')) != lock_body((ROOT / 'requirements.lock').read_text(encoding='utf-8')):
            raise AssertionError('requirements.lock differs from uv.lock; re-export it before release')
        run('Install locked test environment', ['uv', 'sync', '--locked', '--extra', 'test', '--python', sys.executable])
        python = temp / 'test-environment' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        tests = [f'tests/test_{name}.py' for name in WINDOWS_TESTS] if os.name == 'nt' else []
        run('Python regression tests', [str(python), '-m', 'pytest', '-q', *tests, '--junitxml', str(temp / 'python-tests.xml')])
        suite = ET.parse(temp / 'python-tests.xml').getroot().find('testsuite')
        steps[-1]['results'] = {key: int(suite.get(key, 0)) for key in ('tests', 'failures', 'errors', 'skipped')}
        ui_tests = list(map(str, test_files(ROOT)))
        run('Frontend regression tests', ['node', '--test', '--test-reporter=dot', *ui_tests])
        run('Build source and wheel', ['uv', 'build', '--quiet', '--out-dir', str(package_dir)])
        wheel, = package_dir.glob('*.whl')
        source, = package_dir.glob('*.tar.gz')
        for archive in (source, wheel):
            count = inspect_archive(archive)
            steps.append({'name': 'Archive contents: ' + archive.name, 'files': count, 'status': 'passed'})
        # Test extracted files without the development checkout in sys.path.
        extracted = temp / 'extracted'
        with tarfile.open(source) as archive:
            archive.extractall(extracted, filter='data')
        source_root, = extracted.iterdir()
        source_tests = ['tests/test_distribution.py']
        if os.name != 'nt':
            source_tests.append('tests/test_cleanup_acceptance.py')
        run('Extracted source acceptance', [str(python), '-m', 'pytest', '-q', *source_tests], cwd=source_root)
        install = verify_install(wheel, ROOT / 'requirements.lock')
        steps.append({'name': 'Fresh wheel installation', 'status': 'passed', 'details': install})
        shutil.copyfile(ROOT / 'requirements.lock', package_dir / 'requirements.lock')
        shutil.copyfile(ROOT / 'docs/RELEASE-NOTES.md', package_dir / 'RELEASE-NOTES.md')
        if release_revision() != revision:
            raise RuntimeError('The source revision changed during verification; no release files were saved')
        report = {'version': version, 'commit': revision, 'working_tree_clean': True,
                  'python': sys.version.split()[0], 'platform': sys.platform,
                  'started': started, 'finished': time.time(), 'status': 'passed', 'checks': steps,
                  'not_checked': ['Other native operating systems', 'Other NAS devices',
                      'Real NAS deletion', 'Docker (use the separate container CI job)'],
                  'published': False}
        (package_dir / 'release-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        # uv may create a hidden .gitignore in the build directory. Only publish
        # the intended files so artifact upload filters cannot break SHA256SUMS.
        files = [source, wheel, package_dir / 'requirements.lock',
                 package_dir / 'RELEASE-NOTES.md', package_dir / 'release-report.json']
        checksums = [f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}'
                     for p in sorted(files)]
        (package_dir / 'SHA256SUMS').write_text('\n'.join(checksums)+'\n', encoding='utf-8')
        output.mkdir(parents=True, exist_ok=True)
        for path in [*files, package_dir / 'SHA256SUMS']:
            shutil.copyfile(path, output / path.name)
    print(f'\nVerified local candidate: {output}\nNothing was pushed or published.', flush=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='A new, empty output directory')
    args = parser.parse_args()
    prepare(args.output)


if __name__ == '__main__':
    main()
