from qbclean.site_profiles import profile_for, CATALOG
from copy import deepcopy
import json

import pytest

from qbclean import catalog_sync, site_profiles


def test_reference_catalog_has_provenance_and_unknown_is_not_small():
    for ident, entry in CATALOG['sites'].items():
        assert entry['sources'] and all(k in CATALOG['sources'] for k in entry['sources'])
    head=profile_for({'id':'ptd:mteam'}, {})
    assert head['group']=='head' and not head['manual']
    assert profile_for({'id':'example.org'}, {})['group']=='other'


def test_manual_profile_survives_alias_rename_and_flags_merge_conflicts():
    override={'host:a.pt':{'group':'head','note':'my main'},'host:b.pt':{'group':'potential'}}
    renamed=profile_for({'id':'alias:renamed','hosts':['a.pt']},override)
    assert renamed['group']=='head' and renamed['manual']
    merged=profile_for({'id':'alias:merged','hosts':['a.pt','b.pt']},override)
    assert merged['group']=='other' and merged['label']=='待确认分类'


def test_custom_tier_override_order_and_exact_alias_reference():
    from qbclean.site_profiles import profile_groups
    settings = {'custom': [{'id': 'custom:main', 'label': '我的主力', 'color': 'gold'}],
                'order': ['custom:main', 'potential', 'head']}
    p = profile_for({'id': 'a'}, {'a': {'group': 'custom:main'}}, settings)
    assert (p['label'], p['rank'], p['color'], p['manual']) == ('我的主力', 0, 'gold', True)
    assert profile_for({'id': 'ptd:mteam'}, {}, settings)['rank'] == 2
    assert len(profile_groups(settings)) == len(CATALOG['groups']) + 1
    alias = profile_for({'id': 'alias:renamed', 'hosts': ['pt.gtk.pw']}, {})
    assert alias['group'] == 'general' and alias['sources']
    # Display names alone must never imply station identity.
    assert profile_for({'id': 'alias:M-Team', 'hosts': ['unknown.invalid']}, {})['group'] == 'other'
    conflict = profile_for({'id': 'alias:merged', 'hosts': ['pt.gtk.pw', 'tracker.unknown.invalid']}, {})
    assert conflict['group'] == 'other'


def test_missing_custom_tier_degrades_safely_and_catalog_ids_exist():
    from qbclean.sites import BY_ID
    assert set(CATALOG['sites']).issubset(BY_ID)
    assert len(CATALOG['sites']) >= 330
    assert profile_for({'id': 'old'}, {'old': {'group': 'custom:removed'}})['group'] == 'other'
    assert profile_for({'id': 'ptd:ggpt'}, {})['group'] == 'specialty'
    assert profile_for({'id': 'ptd:btschool'}, {})['group'] == 'general'
    assert profile_for({'id': 'ptd:hdclone'}, {})['group'] == 'general'


def test_builtin_metadata_has_field_specific_sources_and_valid_values():
    assert site_profiles.validate_profiles(CATALOG) is CATALOG
    for entry in CATALOG['sites'].values():
        for field in ('tags', 'anniversary'):
            if entry.get(field):
                assert site_profiles.metadata_source(entry, field).startswith('https://')


@pytest.mark.parametrize('fields', [
    {'tags': [None]}, {'tags': 'film'}, {'tags': ['film', 'film']},
    {'tags': ['film'], 'tags_source': 'unknown'},
    {'anniversary': '02-30'}, {'anniversary': '13-01'}, {'anniversary': '3-1'},
    {'anniversary': '02-29', 'anniversary_source': 'missing'},
    {'founded': True}, {'founded': 9999}, {'group': 'removed'},
])
def test_invalid_synced_metadata_leaves_current_catalog_intact(fields, tmp_path):
    before = deepcopy(CATALOG)
    data = deepcopy(CATALOG)
    entry = data['sites']['ptd:mteam']
    entry.update(anniversary='02-29', anniversary_source=entry['tags_source'], founded=2000)
    entry.update(fields)
    with pytest.raises(ValueError):
        catalog_sync._validate_json('site-profiles.json', data)
    with pytest.raises(ValueError):
        site_profiles.reload_profiles(data)
    (tmp_path/'catalog').mkdir()
    (tmp_path/'catalog/site-profiles.json').write_text(json.dumps(data), encoding='utf-8')
    catalog_sync.apply_cached(tmp_path)
    assert CATALOG == before


def test_manual_tier_keeps_sourced_metadata_and_old_unsourced_dates_stay_hidden(monkeypatch):
    entry = deepcopy(CATALOG['sites']['ptd:mteam'])
    entry.update(anniversary='02-29', founded=2000, anniversary_source=entry['tags_source'])
    monkeypatch.setitem(CATALOG['sites'], 'ptd:mteam', entry)
    profile = profile_for({'id': 'ptd:mteam'}, {'ptd:mteam': {'group': 'potential'}})
    assert profile['manual'] and profile['group'] == 'potential'
    assert profile['tags'] == entry['tags'] and profile['tags_source']
    assert profile['anniversary'] == '02-29' and profile['founded'] == 2000
    del entry['anniversary_source']
    profile = profile_for({'id': 'ptd:mteam'}, {})
    assert profile['anniversary'] == '' and profile['founded'] is None
