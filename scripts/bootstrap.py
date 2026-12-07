"""Install the reviewed dependency set once, then start from this checkout."""
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def fingerprint(root):
    digest = hashlib.sha256(str(root.resolve()).encode())
    for name in ('requirements.lock', 'pyproject.toml', 'scripts/bootstrap.py'):
        digest.update((root / name).read_bytes())
    digest.update(sys.version.encode())
    return digest.hexdigest()


def installed_versions(root):
    names = re.findall(r'^([a-zA-Z0-9_.-]+)==', (root / 'requirements.lock').read_text(), re.M)
    result = {}
    for name in [*names, 'seedharbor']:
        try:
            result[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            result[name] = None
    return result


def prepare(root, stamp, *, run=subprocess.run, installer=None):
    wanted = fingerprint(root)
    try:
        previous = json.loads(stamp.read_text())
    except (OSError, ValueError):
        previous = {}
    if previous.get('fingerprint') == wanted and previous.get('versions') == installed_versions(root):
        return False
    if installer is None:
        if importlib.util.find_spec('pip'):
            installer = [sys.executable, '-m', 'pip', 'install']
        elif shutil.which('uv'):
            installer = ['uv', 'pip', 'install', '--python', sys.executable]
        else:
            run([sys.executable, '-m', 'ensurepip'], check=True)
            installer = [sys.executable, '-m', 'pip', 'install']
    print('正在安装已锁定的依赖；完成后自动启动 SeedHarbor…', flush=True)
    run([*installer, '--require-hashes', '-r', str(root / 'requirements.lock')], check=True)
    run([*installer, '--no-deps', '-e', str(root)], check=True)
    # Write only after both steps succeed; interruption will retry next start.
    value = {'fingerprint': wanted, 'versions': installed_versions(root)}
    temp = stamp.with_suffix('.tmp')
    temp.write_text(json.dumps(value), encoding='utf-8')
    temp.replace(stamp)
    return True


def main():
    if sys.version_info < (3, 11) or sys.prefix == sys.base_prefix:
        raise SystemExit('请使用 Python 3.11+ 的虚拟环境运行启动脚本。')
    root = Path(__file__).resolve().parents[1]
    prepare(root, Path(sys.prefix) / '.seedharbor-install.json')
    os.chdir(root)
    os.execv(sys.executable, [sys.executable, '-m', 'qbclean'])


if __name__ == '__main__':
    main()
