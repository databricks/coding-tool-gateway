"""Report fixture leaks after teardown without exposing environment values."""

import os
import sys
from types import ModuleType
from unittest.mock import NonCallableMock

import pytest

_BEFORE = pytest.StashKey[tuple[dict[str, str], dict[tuple[str, str], NonCallableMock]]]()


def _environment():
    # Pytest changes this between setup/call/teardown and removes it before our final check.
    return {name: value for name, value in os.environ.items() if name != "PYTEST_CURRENT_TEST"}


def _mock_attributes():
    return {
        (name, attribute): value
        for name, module in list(sys.modules.items())
        if (name == "ucode" or name.startswith("ucode.")) and isinstance(module, ModuleType)
        for attribute, value in list(vars(module).items())
        if isinstance(value, NonCallableMock)
    }


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    item.stash[_BEFORE] = _environment(), _mock_attributes()
    yield


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    yield
    before, mocks = item.stash[_BEFORE]
    del item.stash[_BEFORE]
    after = _environment()
    environment = sorted(
        name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
    )
    attributes = sorted(
        f"{module}.{attribute}"
        for (module, attribute), mock in _mock_attributes().items()
        if mocks.get((module, attribute)) is not mock
    )
    if environment:
        # Report the failure, but keep it from contaminating the tests that follow.
        for name in after.keys() - before.keys():
            os.environ.pop(name, None)
        os.environ.update(before)
    if environment or attributes:
        pytest.fail(
            "Fixture teardown leaked state: "
            + "; ".join(
                part
                for part in (
                    "environment keys: " + ", ".join(environment) if environment else "",
                    "mock attributes: " + ", ".join(attributes) if attributes else "",
                )
                if part
            ),
            pytrace=False,
        )
