"""Property-based tests (Hypothesis) encoding every bug class fixed in v0.3.0."""
import json
import math
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given, settings, strategies as st

from qbclean import history as history_mod
from qbclean import poster_cache
from qbclean.client_hub import ClientSyncHub, DEAD_PATTERNS, classify_error_kind, _normalize_qb_row
from qbclean.models import ClientPreferencesUpdate
from qbclean.qbit import QBClient
from qbclean.transmission import TransmissionClient


def _fake_config():
    return SimpleNamespace(
        qb_enabled=True, qb_url='http://qb.local', qb_fallback_urls=(), qb_username='', qb_password='',
        transmission_enabled=False, transmission_url='', transmission_fallback_urls=(),
        transmission_username='', transmission_password='',
    )


qb_torrent_st = st.fixed_dictionaries({
    'hash': st.text(alphabet='0123456789abcdef', min_size=8, max_size=12),
    'name': st.text(alphabet='abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._- ', min_size=1, max_size=30),
    'size': st.integers(min_value=0, max_value=10**12),
    'progress': st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    'state': st.sampled_from(['uploading', 'stalledUP', 'downloading', 'stalledDL', 'pausedUP', 'checkingUP', 'error', 'missingFiles']),
    'upspeed': st.integers(min_value=0, max_value=10**8),
    'dlspeed': st.integers(min_value=0, max_value=10**8),
    'uploaded': st.integers(min_value=0, max_value=10**12),
    'ratio': st.floats(min_value=0.0, max_value=50.0, allow_nan=False, allow_infinity=False),
    'added_on': st.integers(min_value=1_500_000_000, max_value=1_800_000_000),
    'save_path': st.sampled_from(['/vol1/PT', '/vol2/PT', '/data/movies', '']),
    'category': st.sampled_from(['', 'movies', 'tv']),
    'tags': st.lists(st.sampled_from(['hdsky', 'mteam', 'keep', 'from-qb']), max_size=3).map(lambda xs: ', '.join(xs)),
    'tracker': st.sampled_from(['https://tracker.hdsky.me/announce', 'https://kp.m-team.cc/announce', '']),
})


@settings(max_examples=60, deadline=None)
@given(
    rows=st.lists(qb_torrent_st, max_size=60),
    status_sel=st.lists(st.sampled_from(['seeding', 'downloading', 'active', 'paused', 'checking', 'dead', 'error']), max_size=3),
    sort_key=st.sampled_from(['name', 'size', 'progress', 'dlspeed', 'upspeed', 'ratio', 'uploaded', 'added_on']),
    order=st.sampled_from(['asc', 'desc']),
    page=st.integers(min_value=1, max_value=10),
    limit=st.sampled_from([1, 5, 20, 100]),
)
def test_client_hub_query_invariants(rows, status_sel, sort_key, order, page, limit):
    hub = ClientSyncHub(qb_factory=lambda: None, tr_factory=lambda: None)
    hub._qb_items = {r['hash']: _normalize_qb_row(r['hash'], r) for r in rows}
    hub._tr_items = {}
    hub._qb_client_meta = {'id': 'qb', 'name': 'qBittorrent', 'kind': 'qb', 'online': True, 'count': len(hub._qb_items), 'upspeed': 0, 'dlspeed': 0, 'alt_speed': False}
    hub._synced_at = time.time()
    cfg = _fake_config()
    hub._qb_sig = hub._qb_signature(cfg)
    hub._tr_sig = hub._tr_signature(cfg)

    res = hub.query(cfg, client_id='qb', status=','.join(status_sel), sort=sort_key, order=order, page=page, limit=limit)
    total = res['summary']['total']
    assert total == len(hub._qb_items)
    assert res['filtered_total'] <= total
    assert len(res['torrents']) <= limit
    expected_pages = max(1, math.ceil(res['filtered_total'] / limit))
    assert res['total_pages'] == expected_pages
    assert 1 <= res['page'] <= expected_pages
    assert sum(cnt for _, cnt in res['facets']['trackers']) == total
    assert res['facets']['status']['dead'] <= res['facets']['status']['error']

    # Monotonic sort invariant
    vals = [str(r[sort_key]).lower() if sort_key == 'name' else r[sort_key] for r in res['torrents']]
    assert vals == sorted(vals, reverse=(order == 'desc'))


@settings(max_examples=50, deadline=None)
@given(
    initial=st.lists(qb_torrent_st, min_size=1, max_size=25),
    added=st.lists(qb_torrent_st, max_size=10),
    remove_idx=st.lists(st.integers(min_value=0, max_value=24), max_size=5),
)
def test_client_hub_delta_sync_equals_full_sync(initial, added, remove_idx):
    init_map = {r['hash']: dict(r) for r in initial}
    removed = [h for i, h in enumerate(list(init_map.keys())) if i in set(remove_idx)]
    delta_map = {r['hash']: dict(r) for r in added}
    # Also mutate upspeed on one surviving item
    survivors = [h for h in init_map if h not in removed]
    if survivors:
        delta_map[survivors[0]] = {'upspeed': 999999, 'state': 'uploading'}

    responses = [
        {'rid': 1, 'full_update': True, 'torrents': init_map, 'server_state': {'use_alt_speed_limits': False}},
        {'rid': 2, 'full_update': False, 'torrents': delta_map, 'torrents_removed': removed, 'server_state': {'use_alt_speed_limits': True}},
    ]

    class FakeQB:
        def __init__(self, _cfg):
            self.idx = 0
        def login(self):
            return 'v5.0'
        def get(self, path, params=None):
            payload = responses[min(self.idx, len(responses) - 1)]
            self.idx += 1
            return SimpleNamespace(json=lambda: payload)
        def close(self):
            pass

    hub = ClientSyncHub(qb_factory=lambda: FakeQB, tr_factory=lambda: None)
    cfg = _fake_config()
    hub.sync_now(cfg, force_full=True)
    hub.sync_now(cfg, force_full=False)

    # Ground truth full state
    expected_raw = {k: dict(v) for k, v in init_map.items() if k not in removed}
    for k, v in delta_map.items():
        if k in expected_raw:
            expected_raw[k].update(v)
        else:
            expected_raw[k] = dict(v)
    expected_norm = {k: _normalize_qb_row(k, v) for k, v in expected_raw.items()}
    assert hub._qb_items == expected_norm
    assert hub._qb_client_meta['alt_speed'] is True


@settings(max_examples=40, deadline=None)
@given(
    counts=st.lists(st.tuples(st.integers(0, 50), st.integers(0, 200)), min_size=1, max_size=6),
)
def test_history_totals_cache_never_stale(tmp_path_factory, counts):
    d = tmp_path_factory.mktemp('hist')
    expected_tasks = 0
    expected_files = 0
    for idx, (nt, nf) in enumerate(counts):
        pid = f'plan_{idx}'
        report = {
            'plan_id': pid, 'status': 'done', 'started': 1000 + idx, 'finished': 1001 + idx,
            'removed_tasks': [f'h{i}' for i in range(nt)],
            'deleted_files': [f'/f/{i}' for i in range(nf)],
            'removed_directories': [], 'kept_directories': [], 'skipped': [],
        }
        (d / f'execution-{pid}.json').write_text(json.dumps(report), encoding='utf-8')
        expected_tasks += nt
        expected_files += nf
        tot = history_mod.totals(d)
        assert tot['removed_tasks'] == expected_tasks
        assert tot['deleted_files'] == expected_files


@settings(max_examples=60, deadline=None)
@given(
    q=st.text(min_size=1, max_size=120),
    year=st.text(max_size=10),
)
def test_poster_disk_cache_path_safety_and_ttl(q, year):
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        with patch.object(poster_cache, 'data_directory', return_value=d):
            key = (poster_cache._clean_query(q).lower(), str(year).strip()[:4])
            p = poster_cache._disk_path(key)
            # Invariant: path ALWAYS stays strictly inside poster-cache/ (no traversal)
            assert p.resolve().parent == (d / 'poster-cache').resolve()
            val = {'poster': 'data:image/jpeg;base64,AAAA', 'title': 'T', 'year': '2024', 'source': 'imdb'}
            now = 1_700_000_000.0
            poster_cache._write_disk(key, val, 100.0, now)
            assert poster_cache._read_disk(key, now + 50.0) == val
            assert poster_cache._read_disk(key, now + 101.0) is None


@settings(max_examples=40, deadline=None)
@given(
    secret_val=st.text(min_size=1, max_size=30),
    port=st.integers(min_value=1, max_value=65535),
)
def test_preferences_never_leak_or_write_sensitive_keys(secret_val, port):
    raw_qb = {
        'listen_port': port, 'upnp': True, 'save_path': '/data',
        'web_ui_password': secret_val, 'proxy_password': secret_val,
        'dyndns_password': secret_val, 'mail_notification_password': secret_val,
    }
    sent_qb = {}

    class DummyQB(QBClient):
        def __init__(self):
            pass
        def get(self, path, params=None):
            if path == 'app/preferences':
                return SimpleNamespace(json=lambda: dict(raw_qb))
            return SimpleNamespace(text='0')
        @property
        def client(self):
            def _post(url, data=None):
                if data and 'json' in data:
                    sent_qb.update(json.loads(data['json']))
                return SimpleNamespace(status_code=200)
            return SimpleNamespace(post=_post)

    qb = DummyQB()
    prefs = qb.get_preferences()
    for sk in QBClient._SENSITIVE_PREF_KEYS:
        assert sk not in prefs['raw']

    qb.set_preferences(ClientPreferencesUpdate(client_id='qb', values={'web_ui_password': secret_val, 'listen_port': port}))
    assert 'web_ui_password' not in sent_qb
    assert sent_qb.get('listen_port') == port

    sent_tr = {}
    class DummyTR(TransmissionClient):
        def __init__(self):
            pass
        def rpc(self, method, arguments=None):
            if method == 'session-set':
                sent_tr.update(arguments or {})
                return {}
            return {'peer_port': port, 'version': '4.0.6', 'rpc_version': 17, 'config_dir': '/etc/tr'}

    tr = DummyTR()
    tr.set_preferences(ClientPreferencesUpdate(client_id='transmission', values={'version': 'hack', 'config_dir': '/tmp', 'peer_port': port}))
    assert 'version' not in sent_tr
    assert 'config-dir' not in sent_tr
    assert sent_tr.get('peer-port') == port


@settings(max_examples=80, deadline=None)
@given(
    err_code=st.integers(min_value=0, max_value=5),
    err_str=st.one_of(st.text(max_size=60), st.sampled_from(DEAD_PATTERNS)),
)
def test_error_classification_precedence_invariant(err_code, err_str):
    kind = classify_error_kind(err_code, err_str)
    if err_code == 3:
        assert kind == 'local'
    elif err_str and any(p in err_str.lower() for p in DEAD_PATTERNS):
        assert kind == 'dead'
    elif err_code == 2:
        assert kind == 'tracker_err'
    elif err_code == 1:
        assert kind == 'tracker_warn'
    else:
        assert kind == ''
