"""Reproducible synthetic CPU benchmarks; never reads application or NAS data."""
import argparse
import cProfile
import hashlib
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time


def workload(count, windows=False, roots=100):
    root = 'D:/downloads' if windows else '/downloads'
    tasks = [{'hash': f'{i:040x}', 'name': f'film-{i}',
              'save_path': f'{root}/site-{i % roots:03}', 'progress': 1,
              'state': 'stalledUP', 'size': 4096, 'uploaded': 0,
              'added_on': 1, 'completion_on': 1} for i in range(count)]
    files = {t['hash']: [{'name': f"{t['hash']}.bin", 'size': 4096}] for t in tasks}
    disk = [{'path': t['save_path'] + '/' + files[t['hash']][0]['name'],
             'kind': 'file', 'dev': 1, 'ino': i + 1, 'size': 4096,
             'allocated': 4096, 'nlink': 1} for i, t in enumerate(tasks)]
    # A realistic bulk selection concentrated in several download directories.
    selected = [t for i, t in enumerate(tasks) if i % roots < max(1, roots // 10)]
    paths = [f for i, f in enumerate(disk) if i % roots < max(1, roots // 10)]
    return {'captured_at': 1800000000, 'torrents': tasks, 'files': files,
            'files_complete': True, 'trackers': [], 'details': {},
            'disk': {'roots': [root], 'files': disk, 'errors': []}}, {
                'hashes': [t['hash'] for t in selected], 'files': paths}


def code_size(root):
    names = subprocess.check_output(['git', '-C', str(root), 'ls-files', '--cached', '--others', '--exclude-standard', '-z']).decode().split('\0')
    result = {}
    for name in filter(None, names):
        p = root / name
        if not p.is_file():
            continue
        category = ('vendor' if '/vendor/' in name else
                    'tests' if name.startswith('tests/') else
                    'runtime' if name.startswith('qbclean/') and p.suffix in {'.py', '.js', '.css', '.html'} else
                    'assets' if name.startswith('qbclean/') else
                    'docs' if p.suffix == '.md' or name.startswith('docs/') else 'tooling')
        row = result.setdefault(category, {'files': 0, 'bytes': 0, 'lines': 0})
        data = p.read_bytes()
        row['files'] += 1
        row['bytes'] += len(data)
        row['lines'] += data.count(b'\n') if b'\0' not in data else 0
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--count', type=int, default=6000)
    parser.add_argument('--repeat', type=int, default=5)
    parser.add_argument('--roots', type=int, default=100)
    parser.add_argument('--only', nargs='+', choices=['preflight', 'structure', 'treemap', 'analyze'],
                        default=['preflight', 'structure', 'treemap'])
    parser.add_argument('--compare', type=Path, help='Require identical outputs and report median speedups')
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.count < 100 or args.repeat < 3 or args.roots < 1:
        parser.error('use at least 100 tasks and 3 repetitions')
    sys.path.insert(0, str(args.root.resolve()))
    import qbclean
    if not Path(qbclean.__file__).resolve().is_relative_to(args.root.resolve()):
        raise ValueError('Requested source directory was not imported')
    from qbclean.engine import preflight_tasks, prepare_structure, analyze
    from qbclean.models import Policy
    from qbclean.treemap import DiskTree
    results = {'python': platform.python_version(), 'platform': platform.platform(),
               'tasks': args.count, 'roots': args.roots, 'repetitions': args.repeat, 'cases': {}}
    for windows in (False, True):
        snapshot, plan = workload(args.count, windows, args.roots)
        policy = Policy(include_cross_seed=True)
        view = {'disk_scanned': True, 'files_complete': True,
                'roots': snapshot['disk']['roots'], 'disk_files': snapshot['disk']['files']}
        operations = {'preflight': lambda: [t['hash'] for t in preflight_tasks(snapshot, policy, plan)],
                      'structure': lambda: prepare_structure(snapshot, policy),
                      'treemap': lambda: DiskTree(view).browse(), 'analyze': lambda: analyze(snapshot, policy)}
        for label, operation in operations.items():
            if label not in args.only:
                continue
            name = ('windows_' if windows else 'posix_') + label
            operation()  # Discard warmup; no cross-call production cache is retained.
            durations = []
            for _ in range(args.repeat):
                started = time.perf_counter()
                value = operation()
                durations.append(time.perf_counter() - started)
            # Output equivalence is checked independently of wall-clock time.
            canonical = json.dumps(value, sort_keys=True, default=lambda v: sorted(v))
            results['cases'][name] = {'seconds': durations, 'median': statistics.median(durations),
                                     'output_sha256': hashlib.sha256(canonical.encode()).hexdigest()}
            print(name, round(statistics.median(durations), 6), flush=True)
            if args.profile:
                cProfile.runctx('operation()', {}, {'operation': operation}, str(args.profile) + '.' + name)
    if (args.root / '.git').exists():
        results['code_size'] = code_size(args.root)
    if args.compare:
        previous = json.loads(args.compare.read_text())
        if (previous['tasks'], previous.get('roots', 100)) != (args.count, args.roots):
            raise ValueError('Cannot compare different workloads')
        for name, current in results['cases'].items():
            before = previous['cases'][name]
            if before['output_sha256'] != current['output_sha256']:
                raise AssertionError('Output differs: ' + name)
            current['speedup'] = before['median'] / current['median']
            print(name, f"{current['speedup']:.2f}x", flush=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2) + '\n')
    else:
        print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
