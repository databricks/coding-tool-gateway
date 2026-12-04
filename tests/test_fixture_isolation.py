"""Fixture teardown must preserve the environment inherited by a pytest worker."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("inherited", [None, "", "audit-inherited"], ids=["absent", "empty", "set"])
@pytest.mark.parametrize(
    "cases",
    [
        (
            "test_databricks.py::TestApplyPatEnvironment::test_existing_bearer_wins",
            "test_databricks.py::TestApplyPatEnvironment::test_exports_bearer_for_use_pat_state",
        ),
        (
            "test_databricks.py::TestEnsurePatBearer::test_non_empty_env_wins_without_resolving",
            "test_databricks.py::TestEnsurePatBearer::test_exports_pat_when_env_absent",
        ),
        (
            "test_cli.py::TestAuthTokenCommand::test_use_pat_honors_non_empty_bearer_env",
            "test_cli.py::TestAuthTokenCommand::test_use_pat_emits_resolved_pat",
        ),
        (
            "test_cli.py::TestConfigureSharedStateUsePat::test_use_pat_exports_bearer_and_skips_login",
        ),
    ],
    ids=["apply-pat", "ensure-pat", "auth-token", "configure-pat"],
)
def test_bearer_fixtures_restore_inherited_environment(cases, inherited):
    tests_dir = Path(__file__).resolve().parent
    env = dict(os.environ)
    for name in ("UG_TEST_SHARD", "UG_TEST_SHARD_REPORT", "UG_QUARANTINE_FILE", "PYTEST_ADDOPTS"):
        env.pop(name, None)
    if inherited is None:
        env.pop("DATABRICKS_BEARER", None)
    else:
        env["DATABRICKS_BEARER"] = inherited
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, pytest, sys; "
            "before = os.environ.get('DATABRICKS_BEARER'); "
            "result = pytest.main(['-n', '0', '--reruns', '0', '-q', *sys.argv[1:]]); "
            "assert result == 0; "
            "assert os.environ.get('DATABRICKS_BEARER') == before, 'fixture leaked bearer state'",
            *(str(tests_dir / case) for case in cases),
        ],
        cwd=tests_dir.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("safe", [False, True], ids=["mixed-cleanup", "shared-stack"])
@pytest.mark.parametrize("target", ["FUTURE_TEST_SETTING", "ANOTHER_UNRELATED_KEY", "attribute"])
def test_guard_detects_arbitrary_fixture_leaks(tmp_path, target, safe):
    tests_dir = Path(__file__).resolve().parent
    module = tmp_path / "test_guard_case.py"
    if target == "attribute":
        setup = (
            "target = types.ModuleType('ucode.fixture_audit_target')\n"
            "target.operation = lambda: None\n"
            "sys.modules[target.__name__] = target\n"
        )
        fixture = (
            "    monkeypatch.setattr(target, 'operation', Mock())\n    yield\n"
            if safe
            else "    with patch.object(target, 'operation'):\n        yield\n"
        )
        test = "    monkeypatch.setattr(target, 'operation', lambda: None)\n"
        expected = "mock attributes: ucode.fixture_audit_target.operation"
    else:
        setup = f"KEY = {target!r}\n"
        fixture = (
            "    monkeypatch.setenv(KEY, '')\n"
            "    monkeypatch.delenv(KEY)\n"
            "    yield\n"
            "    os.environ.pop(KEY, None)\n"
            if safe
            else "    original = os.environ.pop(KEY)\n    yield\n    os.environ[KEY] = original\n"
        )
        test = "    monkeypatch.setenv(KEY, 'audit-sensitive-replacement')\n"
        expected = f"environment keys: {target}"
    # Unit autouse fixtures initialize monkeypatch before a local fixture that omits it.
    module.write_text(
        "import os, sys, types, pytest\nfrom unittest.mock import Mock, patch\n"
        "@pytest.fixture(autouse=True)\ndef _shared_stack(monkeypatch):\n    pass\n"
        + setup
        + "@pytest.fixture(autouse=True)\n"
        + ("def outer(monkeypatch):\n" if safe else "def outer():\n")
        + fixture
        + "def test_replacement(monkeypatch):\n"
        + test,
        encoding="utf-8",
    )
    env = dict(os.environ)
    for name in ("UG_TEST_SHARD", "UG_TEST_SHARD_REPORT", "UG_QUARANTINE_FILE", "PYTEST_ADDOPTS"):
        env.pop(name, None)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(tests_dir.parent), env.get("PYTHONPATH")])
    )
    if target != "attribute":
        env[target] = "audit-sensitive-original"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, pytest, sys; "
            "key = sys.argv[1]; before = os.environ.get(key); "
            "result = pytest.main(['-p', 'tests.fixture_isolation', '-n', '0', "
            "'--reruns', '0', '-q', sys.argv[2]]); "
            "assert os.environ.get(key) == before, 'guard did not restore environment'; "
            "sys.exit(result)",
            target,
            str(module),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = result.stdout + result.stderr
    assert result.returncode == (0 if safe else 1), output
    if not safe:
        assert expected in output
    assert "audit-sensitive-original" not in output
    assert "audit-sensitive-replacement" not in output
