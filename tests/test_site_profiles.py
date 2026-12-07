from qbclean.site_profiles import profile_for, CATALOG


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
