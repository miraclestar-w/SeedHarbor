import copy
import json

import pytest

from qbclean.engine import analyze, prepare_structure
from qbclean.models import Policy
from qbclean.releases import CATALOG, GROUPS, parse_name, task_clues, resolve_clues
from qbclean.sites import BY_ID
from test_engine import fixture_snapshot, A, B


def release(name, files=(), **task):
    return resolve_clues(task_clues({'name': name, **task}, [{'name': f} for f in files]))


@pytest.mark.parametrize('name,site,group', [
    ('Film.2020.1080p.BluRay.x265-FRDS.mkv', 'keepfrds', 'FRDS'),
    ('Film.2020.1080p.WEB-DL.H264-hhweb.mp4.!qB', 'hhanclub', 'HHWEB'),
    ('Film.2020.2160p.Blu-ray.REMUX.DV.HEVC@HDHome.iso', 'hdhome', 'HDHome'),
    ('Film.2020.WEB-DL.1080p.H265-UBWEB.mkv.part', 'ubits', 'UBWEB'),
    ('Film.2020.1080p.x265 [CMCT]', 'springsunday', 'CMCT'),
    ('Film.2020.1080p.x265-FRDS [简繁中字]', 'keepfrds', 'FRDS'),
    ('Film.2020.1080p.x265-REPACK-FRDS', 'keepfrds', 'FRDS'),
    ('Film-2020-FRDS', 'keepfrds', 'FRDS'),
    ('Concert.2022.FLAC-ADMusic', 'audiences', 'ADMusic'),
])
def test_release_signature_and_case(name, site, group):
    r = release(name)
    assert r['sites'] == ['ptd:' + site]
    assert r['groups'][0]['group'] == group
    assert r['groups'][0]['source'] == 'catalog'


@pytest.mark.parametrize('name', [
    'Dream.2020.1080p.BluRay', 'FRDS', 'Film-FRDS',
    '[HDHome] Film.2020.1080p', 'Film.2020.1080p-DTS-HD',
    'Film.2020.1080p-CHDWEBExtra', 'Film.2020.1080p-FRDS2',
    'Film.2020.1080p-WEB-DL', 'Film.2020.1080p-1080',
])
def test_no_title_tracker_prefix_codec_or_partial_group_false_positive(name):
    assert not release(name)['sites']


def test_renamed_task_uses_all_cached_files_and_disc_folder_without_save_path():
    r = release('中文显示名', ['Movie.2024.2160p.BluRay-HDHome/BDMV/STREAM/00001.m2ts'],
                save_path='/nas/FRDS', content_path='/nas/Film.2024.1080p-CHD')
    assert r['sites'] == ['ptd:hdhome']
    assert {'蓝光', '原盘', '2160p / 4K'} <= set(r['tags'])
    assert r['groups'][0]['evidence'][0]['source'] == 'directory'
    assert not release('中文显示名', ['plain.mkv'], save_path='/nas/Film.2024.1080p-FRDS')['sites']


def test_sidecar_subtitles_and_generic_directory_do_not_attribute_release():
    r = release('中文显示名', ['FRDS/plain.mkv', '4K/plain.mkv', 'Film.2024.1080p-FRDS.ass'])
    assert r['sites'] == [] and r['tags'] == []


def test_bluray_is_not_automatically_original_disc_or_remux():
    r = release('Film.2020.1080p.BluRay.x265-FRDS.mkv')
    assert set(r['tags']) == {'1080p', '蓝光', 'H.265'}
    r = release('Film.2020.2160p.UHD.BluRay.REMUX.HEVC.HDR10+.TrueHD.Atmos-CHD')
    assert {'2160p / 4K', 'Remux', 'HDR', 'Atmos', 'H.265', '蓝光'} <= set(r['tags'])
    assert '原盘' not in r['tags']


def test_origin_can_be_absent_from_seeding_sites_and_upload_unchanged():
    snapshot = fixture_snapshot()
    for t in snapshot['torrents']:
        t['name'] = 'Film.2020.1080p.BluRay.x265-FRDS'
    before = copy.deepcopy(snapshot)
    view = analyze(snapshot, Policy())
    group, = view['cross_seed']['resources']
    assert group['sites'] == ['a.pt', 'b.pt']
    assert group['release']['sites'] == ['ptd:keepfrds']
    assert len(group['release']['groups']) == 1
    assert group['uploaded'] == 200 and group['allocated'] == 4096
    assert snapshot == before


def test_multiple_publishers_in_shared_collection_are_all_preserved():
    snapshot = fixture_snapshot()
    snapshot['torrents'][0]['name'] = 'Film.2020.1080p.x265-FRDS'
    snapshot['torrents'][1]['name'] = 'Film.2020.1080p.x265-HDHome'
    r = analyze(snapshot, Policy())['cross_seed']['resources'][0]['release']
    assert r['status'] == 'mixed'
    assert r['sites'] == ['ptd:hdhome', 'ptd:keepfrds']
    assert {g['group'] for g in r['groups']} == {'FRDS', 'HDHome'}


def test_unknown_group_is_editable_and_override_is_case_insensitive():
    clues = task_clues({'name': 'Film.2024.1080p-CustomGroup'}, [])
    assert resolve_clues(clues)['status'] == 'unmatched'
    manual = resolve_clues(clues, {'customgroup': 'ptd:hdhome'})
    assert manual['sites'] == ['ptd:hdhome']
    assert manual['groups'][0]['source'] == 'manual'
    ignored = resolve_clues(clues, {'customgroup': ''})
    assert ignored['status'] == 'unmatched' and ignored['groups'][0]['ignored']
    assert not resolve_clues(clues, {'customgroup': 'invalid'})['sites']


def test_overrides_reuse_structure_without_reading_files_again():
    snapshot = fixture_snapshot()
    snapshot['torrents'][0]['name'] = 'Film.2024.1080p-FRDS'
    structure = prepare_structure(snapshot, Policy())
    before = copy.deepcopy(structure)
    view = analyze(snapshot, Policy(), structure=structure, release_mappings={'frds': 'ptd:hdhome'})
    assert view['tasks'][0]['release']['sites'] == ['ptd:hdhome']
    assert structure == before
    assert analyze(snapshot, Policy(), structure=structure)['tasks'][0]['release']['sites'] == ['ptd:keepfrds']


def test_catalog_has_unique_groups_canonical_stations_and_sources():
    groups = [g.casefold() for s in CATALOG['sites'] for g in s['groups']]
    assert len(groups) == len(set(groups)) == len(GROUPS)
    for site in CATALOG['sites']:
        assert 'ptd:' + site['id'] in BY_ID
        assert site['source'] in CATALOG['sources']


@pytest.mark.parametrize('group,site', [
    ('CSWEB', 'cspt'), ('LongWeb', 'longpt'), ('NHDWEB', 'novahd'),
    ('beAst', 'hd4fans'), ('FFansWEB', 'ptsbao'), ('FROGWeb', 'qingwa'),
    ('BtsHD', 'btschool'), ('HDo', 'hddolby'), ('playWEB', 'filelist'),
    ('CafeTV', 'ptcafe'), ('HDPTWEB', 'hdpt'), ('ADMusic', 'audiences'),
])
def test_expanded_group_sources(group, site):
    assert release('Movie.2024.1080p-' + group)['sites'] == ['ptd:' + site]
