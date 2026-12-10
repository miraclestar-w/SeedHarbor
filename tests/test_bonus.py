import pytest

from qbclean import bonus


def test_presets_match_known_site_curves():
    # CHDBits screenshot verification: A=5359.5, B0=120, L=300 => 115.728
    assert round(bonus.curve_b(5359.5, bonus.PRESETS['ptd:chdbits']), 3) == 115.728
    # HDHome screenshot verification: A=6082.5, B0=120, L=800 => 110.01 (+43*0.2 +2 = 120.61)
    assert round(bonus.curve_b(6082.5, bonus.PRESETS['ptd:hdhome']) + 43 * 0.2 + 2.0, 2) == 120.61
    # HHanClub shifted arctan stays bounded in [0, 40]
    assert 0.0 <= bonus.curve_b(100.0, bonus.PRESETS['ptd:hhanclub']) <= 40.0
    assert 35.0 < bonus.curve_b(5000.0, bonus.PRESETS['ptd:hhanclub']) <= 40.0


def test_site_bonus_efficiency_and_marginal_loss():
    now = 1_750_000_000.0
    tasks = [
        # Old, low-seeder official torrent -> gold high efficiency
        {
            'hash': 'a' * 40, 'size': 50 * bonus.GIB, 'progress': 1.0, 'state': 'uploading',
            'added_on': now - 20 * bonus.WEEK, 'num_complete': 2, 'seeding_time': 2 * bonus.DAY,
            'release': {'official': True, 'site_id': 'ptd:hdhome'},
        },
        # Brand new, crowded non-official torrent -> low efficiency
        {
            'hash': 'b' * 40, 'size': 50 * bonus.GIB, 'progress': 1.0, 'state': 'uploading',
            'added_on': now - 0.5 * bonus.WEEK, 'num_complete': 80, 'seeding_time': 2 * bonus.DAY,
            'release': {'official': False},
        },
    ]
    summary, per_task = bonus.analyze_site_bonus('ptd:hdhome', {'hdhome.org'}, tasks, now=now)
    gold = per_task['a' * 40]
    low = per_task['b' * 40]
    assert gold['tier'] in ('top', 'gold')
    assert low['tier'] == 'low'
    assert gold['a_per_gib'] > low['a_per_gib'] * 5
    assert gold['marginal_b'] > low['marginal_b']
    assert summary['official_count'] == 1
    assert summary['official_bonus'] == 0.2


def test_hdsky_audiences_and_hdarea_v2_formulas():
    now = 1_750_000_000.0
    sample = [{
        'hash': 'c' * 40, 'size': 20 * bonus.GIB, 'progress': 1.0, 'state': 'uploading',
        'added_on': now - 10 * bonus.WEEK, 'num_complete': 2, 'seeding_time': 2 * bonus.DAY,
        'release': {'official': True, 'site_id': 'ptd:hdsky'},
    }]
    _, hdsky = bonus.analyze_site_bonus('ptd:hdsky', {'hdsky.me'}, sample, now=now)
    assert hdsky['c' * 40]['a_per_gib'] > 3.0  # K=3 * 2/(2+1) = 2x boost on top of low seeders

    sample[0]['release'] = {'official': True, 'site_id': 'ptd:audiences'}
    _, aud = bonus.analyze_site_bonus('ptd:audiences', {'audiences.me'}, sample, now=now)
    assert aud['c' * 40]['weight'] == 1.5

    _, hda = bonus.analyze_site_bonus('ptd:hdarea', {'hdarea.co'}, sample, now=now)
    assert hda['c' * 40]['a_value'] > 1.0


def test_sanitize_rule_override_rejects_invalid_values():
    clean = bonus.sanitize_rule_override({'b0': '120', 'l': 800, 'donor': True})
    assert clean == {'b0': 120.0, 'l': 800.0, 'donor': True}
    with pytest.raises(ValueError):
        bonus.sanitize_rule_override({'b0': -5})
    with pytest.raises(ValueError):
        bonus.sanitize_rule_override({'l': 'nan'})


def test_bonus_rule_api_persists_and_resets(tmp_path, monkeypatch):
    import importlib
    from fastapi.testclient import TestClient

    monkeypatch.setenv('QBCLEAN_DATA', str(tmp_path))
    from qbclean import server
    importlib.reload(server)
    with TestClient(server.app) as client:
        token = client.get('/api/bootstrap').json()['token']
        headers = {'X-Local-Token': token}

        resp = client.post('/api/bonus/rules', headers=headers, json={
            'site_id': 'ptd:mteam', 'rule': {'b0': 60, 'user_bonus_pct': 12, 'donor': True},
        })
        assert resp.status_code == 200
        assert resp.json()['rule']['b0'] == 60.0
        assert resp.json()['rule']['donor'] is True
        assert server.State().bonus_rules['ptd:mteam']['b0'] == 60.0

        reset = client.post('/api/bonus/rules', headers=headers, json={
            'site_id': 'ptd:mteam', 'reset': True,
        })
        assert reset.status_code == 200
        assert reset.json()['rule']['b0'] == 50.0
        assert 'ptd:mteam' not in server.State().bonus_rules
