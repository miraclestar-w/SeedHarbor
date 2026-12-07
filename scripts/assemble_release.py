"""Verify one CI run's artifacts and assemble immutable Release assets locally."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil


def assemble(artifacts, output, commit):
    artifacts, output = Path(artifacts), Path(output)
    if not re.fullmatch(r'[a-f0-9]{40}', commit) or output.exists():
        raise ValueError('Require an exact source commit and a new output directory')
    source = artifacts / 'seedharbor-release-candidate'
    report = json.loads((source / 'release-report.json').read_text())
    version = report['version']
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:rc\d+)?', version):
        raise ValueError('Invalid release version')
    groups = {'seedharbor-release-candidate': None,
              'seedharbor-desktop-macos-15': ('macos', 'arm64'),
              'seedharbor-desktop-macos-15-intel': ('macos', 'x64'),
              'seedharbor-desktop-windows-latest': ('windows', 'x64')}
    if {p.name for p in artifacts.iterdir()} != set(groups):
        raise ValueError('Unexpected or missing CI artifact groups')
    files = {}
    for group, platform in groups.items():
        folder = artifacts / group
        if platform:
            system, arch = platform
            stem = f'SeedHarbor-{version}-{system}-{arch}'
            names = {stem+'.zip', stem+'-report.json', stem+'-SHA256SUMS'}
            if system == 'macos': names.add(stem+'.dmg')
            report_name, checksum_name = stem+'-report.json', stem+'-SHA256SUMS'
        else:
            names = {f'seedharbor-{version}.tar.gz', f'seedharbor-{version}-py3-none-any.whl',
                     'requirements.lock', 'RELEASE-NOTES.md', 'release-report.json', 'SHA256SUMS'}
            report_name, checksum_name = 'release-report.json', 'SHA256SUMS'
        if folder.is_symlink() or {p.name for p in folder.iterdir()} != names:
            raise ValueError('Unexpected or missing artifact files: '+group)
        if any(p.is_symlink() or not p.is_file() for p in folder.iterdir()):
            raise ValueError('Only regular artifact files are permitted')
        report = json.loads((folder / report_name).read_text())
        if (report.get('commit') != commit or report.get('version') != version or
                report.get('working_tree_clean') is not True or report.get('development_dry_run')):
            raise ValueError('Artifact source revision or build state does not match')
        checks = report.get('checks', [])
        if not checks or any(c.get('status') != 'passed' for c in checks):
            raise ValueError('Artifact checks did not pass')
        if platform:
            if (report.get('platform'), report.get('arch')) != platform:
                raise ValueError('Desktop architecture mismatch')
            required = ['native_window', 'native_relaunch', 'data_preserved', 'update_zip_extraction', 'extracted_backend']
            if system == 'macos': required.append('dmg_integrity')
            if any(not any(c.get(k) == 'passed' for c in checks) for k in required):
                raise ValueError('Missing native desktop acceptance')
            covered = names - {checksum_name, report_name}
        else:
            if report.get('status') != 'passed': raise ValueError('Source checks did not pass')
            covered = names - {checksum_name}
        hashes = {}
        for line in (folder / checksum_name).read_text().splitlines():
            match = re.fullmatch(r'([a-f0-9]{64})  ([^/\\]+)', line)
            if not match or match[2] in hashes or match[2] not in covered:
                raise ValueError('Invalid or duplicate checksum entry')
            hashes[match[2]] = match[1]
        if set(hashes) != covered: raise ValueError('Incomplete checksums')
        for name, digest in hashes.items():
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
                raise ValueError('Artifact checksum mismatch: '+name)
        for name in names:
            target = 'source-SHA256SUMS' if name == 'SHA256SUMS' else name
            if target in files: raise ValueError('Duplicate output asset')
            files[target] = folder / name
    output.mkdir(parents=True)
    for name, path in files.items(): shutil.copy2(path, output / name)
    (output / 'SHA256SUMS').write_text(''.join(
        hashlib.sha256((output/name).read_bytes()).hexdigest()+'  '+name+'\n' for name in sorted(files)))
    return version


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('commit')
    args = parser.parse_args()
    print(assemble(args.artifacts, args.output, args.commit))
