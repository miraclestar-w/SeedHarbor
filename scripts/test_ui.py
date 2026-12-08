"""Run every frontend regression file on all host platforms."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def test_files(root=ROOT):
    paths = sorted((Path(root) / 'tests').glob('*_ui.cjs'))
    if not paths:
        raise RuntimeError('No frontend regression tests found')
    return paths


def main():
    return subprocess.run(['node', '--test', *map(str, test_files())], cwd=ROOT).returncode


if __name__ == '__main__':
    sys.exit(main())
