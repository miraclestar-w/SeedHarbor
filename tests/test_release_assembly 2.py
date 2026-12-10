"""Release assembly rejects mixed revisions, missing checks and altered assets."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from assemble_release import assemble


@pytest.fixture(params=['0.1.0rc2', '0.1.0'])
def artifacts(tmp_path, request):
    root = tmp_path / 'artifacts'; root.mkdir()
    version, commit = request.param, 'a' * 40
    source = root / 'seedharbor-release-candidate'; source.mkdir()
    base = {'version':version,'commit':commit,'working_tree_clean':True,
            'status':'passed','checks':[{'status':'passed'}]}
    (source/'release-report.json').write_text(json.dumps(base))
    for name in (f'seedharbor-{version}.tar.gz',f'seedharbor-{version}-py3-none-any.whl',
                 'requirements.lock','RELEASE-NOTES.md'):
        (source/name).write_bytes(b'generated fixture')
    def checksums(folder, name, files):
        (folder/name).write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in sorted(files)))
    checksums(source,'SHA256SUMS',list(source.iterdir()))
    for runner,system,arch in [('macos-15','macos','arm64'),('macos-15-intel','macos','x64'),('windows-latest','windows','x64')]:
        folder=root/('seedharbor-desktop-'+runner);folder.mkdir()
        stem=f'SeedHarbor-{version}-{system}-{arch}'
        paths=[]
        for extension in (['.zip','.dmg'] if system=='macos' else ['.zip']):
            p=folder/(stem+extension);p.write_bytes(b'generated package');paths.append(p)
        checksums(folder,stem+'-SHA256SUMS',paths)
        checks=[{'status':'passed',key:'passed'} for key in ['native_window','native_relaunch','data_preserved',
            'update_zip_extraction','extracted_backend','dmg_integrity']]
        (folder/(stem+'-report.json')).write_text(json.dumps({**base,'platform':system,'arch':arch,'checks':checks}))
    return root, tmp_path/'release',commit


def test_all_artifacts_verified_before_output_is_created(artifacts):
    root, output, commit=artifacts
    version = json.loads((root/'seedharbor-release-candidate/release-report.json').read_text())['version']
    assert assemble(root,output,commit)==version
    assert len(list(output.iterdir()))==18
    assert len((output/'SHA256SUMS').read_text().splitlines())==17
    with pytest.raises(ValueError):assemble(root,output,commit)


@pytest.mark.parametrize('change',['digest','commit','native','extra','missing','checksums'])
def test_reject_incomplete_or_tampered_release_without_output(artifacts,change):
    root,output,commit=artifacts
    folder=root/'seedharbor-desktop-windows-latest'
    if change=='digest':next(folder.glob('*.zip')).write_bytes(b'changed')
    if change=='extra':(folder/'connection.json').write_text('{}')
    if change=='missing':next(folder.glob('*.zip')).unlink()
    if change=='checksums':next(folder.glob('*SHA256SUMS')).write_text('')
    if change in ('commit','native'):
        p=next(folder.glob('*report.json'));r=json.loads(p.read_text())
        if change=='commit':r['commit']='b'*40
        else:r['checks']=r['checks'][:1]
        p.write_text(json.dumps(r))
    with pytest.raises(ValueError):assemble(root,output,commit)
    assert not output.exists()


@pytest.mark.parametrize('version', ['0.1.0a1', '0.1.0b1', '0.1.0.dev1', '0.1.0.post1', '0.1.0-rc1'])
def test_unsupported_versions_cannot_reach_stable_publish_branch(artifacts, version):
    root, output, commit = artifacts
    path = root/'seedharbor-release-candidate/release-report.json'
    report = json.loads(path.read_text())
    report['version'] = version
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match='Invalid release version'):
        assemble(root, output, commit)
    assert not output.exists()
