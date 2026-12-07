"""Install a built wheel in a new environment and test both access modes, away from source."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile

from smoke_container import check_application


def isolated_environment(data, port, password=None):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('QBCLEAN_', 'PYTHON', 'UV_', 'SEEDHARBOR_')) and k != 'VIRTUAL_ENV'}
    env.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', QBCLEAN_DATA=str(data),
               QBCLEAN_PORT=str(port), QBCLEAN_BIND='127.0.0.1',
               QBCLEAN_ACCESS='password' if password else 'local',
               QBCLEAN_ALLOWED_HOSTS='127.0.0.1')
    if password:
        env['QBCLEAN_PASSWORD'] = password
    return env


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def verify_install(wheel, lock, *, report=None):
    wheel, lock = Path(wheel).resolve(), Path(lock).resolve()
    if not wheel.is_file() or wheel.suffix != '.whl' or not lock.is_file():
        raise ValueError('Provide an existing wheel and requirements.lock')
    uv = shutil.which('uv')
    if not uv:
        raise RuntimeError('Install uv before verifying distribution packages')
    with tempfile.TemporaryDirectory(prefix='seedharbor-install-') as name:
        # macOS exposes /var through /private/var, and CI can use other temp
        # symlinks. Compare canonical paths without relaxing install isolation.
        root = Path(name).resolve()
        env_root = root / 'environment'
        env = isolated_environment(root / 'data', 1)
        def run(args):
            return subprocess.run(args, cwd=root, env=env, check=True, timeout=300)
        run([uv, 'venv', '--python', sys.executable, str(env_root)])
        scripts = env_root / ('Scripts' if os.name == 'nt' else 'bin')
        python = scripts / ('python.exe' if os.name == 'nt' else 'python')
        run([uv, 'pip', 'install', '--python', str(python), '--require-hashes', '-r', str(lock)])
        run([uv, 'pip', 'install', '--python', str(python), '--no-deps', str(wheel)])
        run([uv, 'pip', 'check', '--python', str(python)])
        location = subprocess.check_output([str(python), '-I', '-c',
            'import qbclean; print(qbclean.__file__)'], cwd=root, env=env, text=True, encoding='utf-8').strip()
        if not Path(location).resolve().is_relative_to(env_root.resolve()):
            raise AssertionError('Application was imported from the development checkout')
        results = []
        for password in (None, secrets.token_urlsafe(24)):
            mode = 'password' if password else 'local'
            port = free_port()
            app_env = isolated_environment(root / ('data-' + mode), port, password)
            # Exercise the installed console entry point, not `python` in the source checkout.
            entrypoint = scripts / ('seedharbor.exe' if os.name == 'nt' else 'seedharbor')
            with (root / ('startup-' + mode + '.log')).open('w+', encoding='utf-8') as log:
                process = subprocess.Popen([str(entrypoint)], cwd=root, env=app_env,
                                           stdout=log, stderr=subprocess.STDOUT)
                try:
                    results.append(check_application(f'http://127.0.0.1:{port}', password, timeout=20))
                except Exception:
                    log.seek(0)
                    print(log.read()[-4000:], file=sys.stderr)
                    raise
                finally:
                    if os.name == 'nt' and process.poll() is None:
                        # The installed .exe launcher owns a Python child.
                        # End this isolated test's tree so the child releases
                        # its data lock before TemporaryDirectory is removed.
                        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                       check=True, capture_output=True, timeout=15)
                    else:
                        process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
        result = {'wheel': wheel.name, 'python': sys.version.split()[0], 'platform': sys.platform,
                  'installed_outside_checkout': True, 'checks': results}
    if report:
        Path(report).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wheel', type=Path)
    parser.add_argument('--lock', type=Path, default=Path(__file__).resolve().parents[1] / 'requirements.lock')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    verify_install(args.wheel, args.lock, report=args.report)


if __name__ == '__main__':
    main()
