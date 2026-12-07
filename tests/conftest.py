"""Use the same filesystem worker that SSH selects on the current host."""
import os
import sys
import types

import pytest


@pytest.fixture
def native_worker(monkeypatch):
    if os.name != 'nt':
        from qbclean import remote
        return remote
    from qbclean.ssh import worker_source
    source = worker_source()
    paths = types.ModuleType('seedharbor_paths')
    exec(source['paths'], paths.__dict__)
    monkeypatch.setitem(sys.modules, 'seedharbor_paths', paths)
    worker = types.ModuleType('worker_test')
    exec(source['common'], worker.__dict__)
    exec(source['windows'], worker.__dict__)
    return worker
