"""Report environment and Mock leaks at pytest fixture scope boundaries."""

import os
import sys
from types import ModuleType
from unittest.mock import NonCallableMock

import pytest

_CHECKPOINTS = pytest.StashKey[dict]()
_SCOPES = ("function", "class", "module", "package", "session")


def _environment():
    # Pytest owns this key and changes it between setup, call and teardown.
    return {name: value for name, value in os.environ.items() if name != "PYTEST_CURRENT_TEST"}


def _mock_attributes():
    return {
        (name, attribute): value
        for name, module in list(sys.modules.items())
        if (name == "ucode" or name.startswith("ucode.")) and isinstance(module, ModuleType)
        for attribute, value in list(vars(module).items())
        if isinstance(value, NonCallableMock)
    }


def _snapshot():
    return _environment(), _mock_attributes()


def _check(key, config):
    before, mocks = config.stash[_CHECKPOINTS].pop(key)
    after, current_mocks = _snapshot()
    environment = sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )
    attributes = sorted(
        f"{module}.{attribute}"
        for (module, attribute), mock in current_mocks.items()
        if mocks.get((module, attribute)) is not mock
    )
    if environment or attributes:
        details = []
        if environment:
            details.append("environment keys: " + ", ".join(environment))
        if attributes:
            details.append("mock attributes: " + ", ".join(attributes))
        pytest.fail(
            f"Fixture teardown leaked state: {key[0]} scope; " + "; ".join(details), pytrace=False
        )


def _checkpoint(scope, node, config, before=None):
    checkpoints = config.stash.setdefault(_CHECKPOINTS, {})
    key = scope, node
    if key not in checkpoints:
        checkpoints[key] = before if before is not None else _snapshot()
        # Register before pytest schedules the first fixture's finalizer: check this node last.
        node.addfinalizer(lambda: _check(key, config))


def _rebase(scope, before, after, config):
    # A lazily requested outer fixture can outlive a lower scope that is already active.
    for (lower_scope, _), (environment, mocks) in config.stash[_CHECKPOINTS].items():
        if _SCOPES.index(lower_scope) >= _SCOPES.index(scope):
            continue
        for name in before[0].keys() | after[0].keys():
            if before[0].get(name) != after[0].get(name):
                if name in after[0]:
                    environment[name] = after[0][name]
                else:
                    environment.pop(name, None)
        for name in before[1].keys() | after[1].keys():
            if before[1].get(name) is not after[1].get(name):
                if name in after[1]:
                    mocks[name] = after[1][name]
                else:
                    mocks.pop(name, None)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_fixture_setup(fixturedef, request):
    scope, config = request.scope, request.config
    if scope == "function":
        _checkpoint(scope, request.node, config)
        yield
        return
    before = _snapshot()
    _checkpoint(scope, request.node, config, before)
    teardown_before = None

    def begin_teardown():
        nonlocal teardown_before
        teardown_before = _snapshot()

    def end_teardown():
        if teardown_before is not None:
            _rebase(scope, teardown_before, _snapshot(), config)

    request.addfinalizer(end_teardown)
    yield
    _rebase(scope, before, _snapshot(), config)
    request.addfinalizer(begin_teardown)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    # Marker skips can happen before the node is active; only add this fallback once setup ran.
    _checkpoint("function", item, item.config)
    yield
