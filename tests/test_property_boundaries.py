"""Generated IO-boundary and journal checks on isolated, disposable inputs."""
import copy
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import hashlib
from types import SimpleNamespace
from unittest.mock import patch

from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
import pytest

from qbclean import credentials, desktop_update, operations, results
from qbclean.models import Connection, Execute, Policy
from qbclean.settings_transfer import export_settings, validate_bundle
from test_updates import archive
from qbclean.qbit import task_fingerprint
from qbclean.sites import public_site_url


class ReconciliationMachine(RuleBasedStateMachine):
    """Arbitrary writes, lost receipts, rechecks and reappearances; no replay IO."""

    def __init__(self):
        super().__init__()
        self.report = dict(removed_tasks=[], deleted_files=[], removed_directories=[], skipped=[])
        self.op = operations.begin(self.report, 'files', [f'/data/{i}' for i in range(8)], lambda: None)
        self.present = set(self.op['items'])
        self.staged = set()
        self.confirmed, self.unresolved = set(), set(self.op['items'])

    @rule(index=st.integers(0, 7), present=st.booleans())
    def external_change(self, index, present):
        name = f'/data/{index}'
        if present:
            self.present.add(name)
        else:
            self.present.discard(name)

    @rule(index=st.integers(0, 7), staged=st.booleans())
    def staging_changes(self, index, staged):
        name = f'/data/{index}'
        if staged:
            self.staged.add(name)
        else:
            self.staged.discard(name)

    @rule(index=st.integers(0, 7))
    def receive_success(self, index):
        name = f'/data/{index}'
        if name in self.unresolved:
            self.present.discard(name)
            self.staged.discard(name)
            operations.confirm(self.report, self.op, name)
            self.confirmed.add(name)
            self.unresolved.remove(name)

    @rule(visible=st.sets(st.integers(0, 7)), offline=st.booleans())
    def check(self, visible, offline):
        queried = self.unresolved & {f'/data/{i}' for i in visible}
        def reader(paths):
            assert set(paths) == self.unresolved
            if offline:
                raise TimeoutError('simulated offline')
            return {'results': [{'path': p, 'status': 'recovery' if p in self.staged else 'present' if p in self.present else 'missing',
                                 'file': {}, 'recovery_path': '/staging' + p}
                                for p in paths if p in queried]}
        operations.reconcile(self.report, lambda: pytest.fail('unexpected downloader read'), reader, lambda: None)
        if not offline:
            resolved = queried - self.staged
            self.confirmed |= resolved - self.present
            self.unresolved -= resolved

    @rule()
    def restart(self):
        self.report = json.loads(json.dumps(self.report))
        self.op = self.report['operations'][0]

    @invariant()
    def journal_matches_observations(self):
        assert set(self.report['deleted_files']) == self.confirmed
        assert len(self.report['deleted_files']) == len(self.confirmed)
        assert set(self.op['pending']) == self.unresolved
        assert not self.confirmed & self.unresolved
        assert set(self.report.get('recovery_paths', {})) <= self.unresolved


TestReconciliationMachine = ReconciliationMachine.TestCase
TestReconciliationMachine.settings = settings(max_examples=150, stateful_step_count=60, deadline=None)


@given(st.text(min_size=1, max_size=100), st.lists(st.booleans(), min_size=3, max_size=3))
@settings(max_examples=100)
def test_encrypted_credentials_roundtrip_only_enabled_connections(secret, enabled):
    with tempfile.TemporaryDirectory(prefix='seedharbor-credentials-') as directory:
        root = Path(directory)
        connection = Connection(qb_enabled=enabled[0], transmission_enabled=enabled[1], ssh_enabled=enabled[2],
                                qb_password=secret, transmission_password=secret, ssh_password=secret)
        credentials.save_passwords(root, connection)
        expected = {key: secret for key, active in zip(credentials.SECRET_FIELDS, enabled) if active}
        assert credentials.load_passwords(root) == expected
        if expected:
            assert (root / credentials.STORE_FILE).read_bytes().startswith(b'gAAAA')
            if os.name != 'nt':
                assert (root / credentials.STORE_FILE).stat().st_mode & 0o777 == 0o600
            # A one-byte change must fail authentication, never return plaintext.
            path = root / credentials.STORE_FILE
            token = bytearray(path.read_bytes())
            token[len(token) // 2] ^= 1
            path.write_bytes(token)
            assert credentials.load_passwords(root) == {}
        connection.qb_enabled = connection.transmission_enabled = connection.ssh_enabled = False
        credentials.save_passwords(root, connection)
        assert not (root / credentials.STORE_FILE).exists()


@given(st.text(min_size=1, max_size=60), st.lists(st.text(alphabet='abCD012', min_size=1, max_size=8), max_size=8))
def test_settings_export_whitelists_fields_and_validation_is_idempotent(secret, roots):
    state = SimpleNamespace(policy=Policy(scan_roots=['/data/' + p for p in roots]),
                            connection=Connection(qb_password=secret), snapshot={'private': secret},
                            profile_group_settings={}, site_profiles={}, release_mappings={}, filter_presets={})
    first = export_settings(state)
    state.connection.qb_password += 'changed'
    state.snapshot = {'private': 'different'}
    second = export_settings(state)
    first.pop('created_at'); second.pop('created_at')
    assert first == second
    clean = validate_bundle(first)
    assert validate_bundle({**first, 'sections': clean}) == clean
    assert 'connection' not in first and 'snapshot' not in first


@given(st.text(alphabet='abcXYZ012_-', min_size=1, max_size=16),
       st.sampled_from(['../', '/', 'SeedHarbor/../', 'SeedHarbor/x/../../', 'SeedHarbor/a\\', 'SeedHarbor/a:']))
@settings(max_examples=100)
def test_generated_update_paths_cannot_escape_or_use_windows_aliases(name, prefix):
    with tempfile.TemporaryDirectory(prefix='seedharbor-archive-') as directory:
        root = Path(directory)
        sentinel = root / name
        sentinel.write_bytes(b'preserve')
        source = root / 'input.zip'
        archive(source, [(prefix + name, b'overwrite', stat.S_IFREG | 0o644)])
        with pytest.raises(ValueError):
            desktop_update.extract_archive(source, root / 'output', 'windows')
        assert sentinel.read_bytes() == b'preserve'
        assert not any(p.is_file() for p in (root / 'output').rglob('*'))


@given(st.lists(st.sampled_from(['missing', 'present', 'unknown', 'omitted']), min_size=1, max_size=25), st.booleans())
def test_verification_preserves_history_and_unknown_is_never_success(statuses, offline):
    report = {'deleted_files': [f'/data/{i}' for i in range(len(statuses))]}
    original = copy.deepcopy(report)
    def reader(paths):
        assert paths == report['deleted_files']
        if offline:
            raise TimeoutError()
        return {'results': [{'path': p, 'status': s} for p, s in zip(paths, statuses) if s != 'omitted']}
    value = results.verification(report, lambda: [], reader)
    assert report == original
    assert value['absent'] == (0 if offline else statuses.count('missing'))
    assert value['unknown'] == (len(statuses) if offline else sum(s in {'unknown', 'omitted'} for s in statuses))
    assert (value['status'] == 'verified') == (not offline and all(s == 'missing' for s in statuses))


@given(st.lists(st.tuples(st.booleans(), st.booleans(), st.booleans(), st.booleans()), min_size=1, max_size=40),
       st.booleans(), st.booleans())
def test_plan_consumed_once_only_after_all_consent_and_job_admission(actions, protected, unmeasured):
    from fastapi import HTTPException
    from qbclean import server
    state = SimpleNamespace(lock=threading.RLock(), plans={'reviewed': {
        'id': 'reviewed', 'overridden_tasks': ['task'] if protected else [],
        'unmeasured_files': ['/data/f'] if unmeasured else []}})
    accepted = False
    allocations = []
    for confirmation, protect_consent, scope_consent, admitted in actions:
        def allocate(*_a, **_kw):
            if not admitted:
                raise HTTPException(409, 'busy')
            allocations.append(1)
            return {'status': 'done'}  # Fast completion cannot reuse the plan.
        should_accept = not accepted and confirmation and (not protected or protect_consent) and (not unmeasured or scope_consent) and admitted
        with patch.multiple(server, state=state, idle_required=lambda: None,
                            save=lambda *args: None, start_job=allocate):
            request = Execute(plan_id='reviewed', confirmation='确认清理' if confirmation else 'no',
                              confirm_protected=protect_consent, confirm_unmeasured=scope_consent)
            if should_accept:
                server.execute(request)
            else:
                with pytest.raises(HTTPException):
                    server.execute(request)
        accepted |= should_accept
        assert len(allocations) == int(accepted)
        assert ('reviewed' in state.plans) == (not accepted)


@given(st.floats(min_value=0, max_value=.999999, allow_nan=False),
       st.floats(min_value=0, max_value=.999999, allow_nan=False), st.integers(0, 10**15),
       st.sampled_from(['hash', 'name', 'save_path', 'content_path', 'download_path', 'size', 'added_on', 'edit_date']))
def test_task_fingerprint_ignores_transfer_counters_but_not_file_identity(progress, later, uploaded, field):
    task = {'hash': 'a', 'name': 'movie', 'save_path': '/data', 'progress': progress, 'state': 'downloading', 'uploaded': 0}
    changed = {**task, 'uploaded': uploaded, 'progress': later, 'state': 'stalledDL'}
    assert task_fingerprint([task]) == task_fingerprint([changed])
    assert task_fingerprint([task]) != task_fingerprint([{**task, 'progress': 1}])
    assert task_fingerprint([task]) != task_fingerprint([{**task, field: 'changed'}])


@given(st.text(alphabet='abc012', min_size=1, max_size=40), st.sampled_from(['user', 'query', 'fragment', 'control', 'script']))
def test_site_links_never_include_credentials_or_active_url_schemes(value, kind):
    urls = {'user': f'https://{value}@site.invalid/', 'query': f'https://site.invalid/?key={value}',
            'fragment': f'https://site.invalid/#{value}', 'control': f'https://site.invalid/{value}\ninside',
            'script': f'javascript:{value}'}
    assert public_site_url(urls[kind]) == ''


@given(st.lists(st.sampled_from(['missing', 'present', 'unknown']), min_size=2, max_size=10))
def test_duplicate_observations_never_confirm_absence_or_depend_on_order(statuses):
    rows = [{'path': '/data/file', 'status': s, 'file': {}} for s in statuses]
    for order in (rows, rows[::-1]):
        report = dict(removed_tasks=[], deleted_files=[], removed_directories=[], skipped=[])
        operation = operations.begin(report, 'files', ['/data/file'], lambda: None)
        operations.reconcile(report, lambda: [], lambda _: {'results': order}, lambda: None)
        assert report['deleted_files'] == []
        assert operation['pending'] == ['/data/file']
        verified = results.verification({'deleted_files': ['/data/file']}, lambda: [], lambda _: {'results': order})
        assert verified['absent'] == 0 and verified['unknown'] == 1


@settings(max_examples=100)
@given(st.binary(min_size=1, max_size=4096), st.sampled_from(['hash', 'size', 'redirect']))
def test_download_integrity_faults_never_produce_an_accepted_update(body, fault):
    import httpx
    from test_updates import release
    from qbclean.updates import select_release
    original_client = httpx.Client
    requests = []
    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={'Location': 'http://127.0.0.1/private'}) if fault == 'redirect' else httpx.Response(200, content=body)
    chosen = select_release([release(digest='sha256:' + hashlib.sha256(body).hexdigest())], '0.1.0', False, 'windows', 'x64')
    chosen['size'] = len(body) + (1 if fault == 'size' else 0)
    if fault == 'hash':
        chosen['digest'] = 'sha256:' + hashlib.sha256(body + b'changed').hexdigest()
    with tempfile.TemporaryDirectory(prefix='seedharbor-download-') as directory:
        with patch.object(httpx, 'Client', lambda **kw: original_client(transport=httpx.MockTransport(handler), **kw)):
            with pytest.raises(ValueError):
                desktop_update.download(chosen, Path(directory) / 'payload.zip', lambda *_: None)
    assert len(requests) == 1


@given(st.lists(st.text(alphabet='abc012', min_size=1, max_size=8), min_size=0, max_size=5),
       st.sampled_from(['credentials.enc', '.credentials.key', 'snapshot.json', 'connection.json', '.hypothesis/state', '.local/private']))
def test_private_runtime_paths_never_enter_distribution(parts, private):
    from test_distribution import release_check
    name = '/'.join([*parts, private])
    with pytest.raises(ValueError):
        release_check.inspect_paths([name])


@settings(max_examples=100)
@given(st.lists(st.tuples(st.integers(0, 1000), st.booleans()), min_size=1, max_size=15), st.data())
def test_archiving_history_preserves_totals_even_when_source_files_remain(records, data):
    from qbclean import history
    with tempfile.TemporaryDirectory(prefix='seedharbor-history-') as directory:
        root = Path(directory)
        for i, (amount, known) in enumerate(records):
            ident = str(i)
            report = dict(plan_id=ident, status='done', started=i, removed_tasks=[ident],
                          deleted_files=[f'/data/{i}'], removed_directories=[])
            file = dict(path=f'/data/{i}', size=amount)
            if known:
                file.update(allocated=amount, dev=1, ino=i, nlink=1)
            (root / f'execution-{i}.json').write_text(json.dumps(report))
            (root / f'plan-{i}.json').write_text(json.dumps({'files': [file]}))
        before = history.totals(root)
        archived = {}
        for i in data.draw(st.permutations(list(range(len(records))))):
            archived[str(i)] = history.totals_entry(history.detail(root, str(i)))
            (root / 'history-archived-totals.json').write_text(json.dumps(archived))
            assert history.totals(root) == before  # Crash before source unlink.
            (root / f'execution-{i}.json').unlink()
            assert history.totals(root) == before
            (root / f'plan-{i}.json').unlink()
            assert history.totals(root) == before
