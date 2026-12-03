from __future__ import annotations

import base64
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from scripts import quarantine_fetch

REPO_ROOT = Path(__file__).resolve().parent.parent


class _Reply:
    """A minimal stand-in for the object urllib.request.urlopen returns."""

    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self._body).encode()


def _capture_urlopen(monkeypatch, body):
    """Patch urlopen to record the request it was called with and return `body`."""
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(request)
        return _Reply(body)

    monkeypatch.setattr(quarantine_fetch.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_mint_workspace_token_uses_m2m_oauth(monkeypatch):
    calls = _capture_urlopen(monkeypatch, {"access_token": "ws-tok"})
    token = quarantine_fetch.mint_workspace_token(
        {
            "LAKEBASE_WORKSPACE_HOST": "ws.example.com/?o=1",
            "DATABRICKS_CLIENT_ID": "sp-id",
            "DATABRICKS_CLIENT_SECRET": "sp-secret",
        }
    )
    assert token == "ws-tok"
    request = calls[0]
    assert request.full_url == "https://ws.example.com/oidc/v1/token"
    assert request.data == b"grant_type=client_credentials&scope=all-apis"
    expected = base64.b64encode(b"sp-id:sp-secret").decode()
    assert request.headers["Authorization"] == f"Basic {expected}"


def test_mint_workspace_token_falls_back_to_static_bearer():
    assert (
        quarantine_fetch.mint_workspace_token(
            {
                "DATABRICKS_BEARER": "static",
                "DATABRICKS_CLIENT_ID": "",
                "DATABRICKS_CLIENT_SECRET": "",
            }
        )
        == "static"
    )


def test_mint_workspace_token_without_credentials_raises():
    with pytest.raises(ValueError, match="no Databricks credentials"):
        quarantine_fetch.mint_workspace_token({"DATABRICKS_BEARER": "", "DATABRICKS_CLIENT_ID": ""})


def test_identity_name_reads_scim_username(monkeypatch):
    calls = _capture_urlopen(monkeypatch, {"userName": "app-uuid-or-email"})
    assert quarantine_fetch.identity_name("https://ws.example.com", "tok") == "app-uuid-or-email"
    request = calls[0]
    assert request.full_url == "https://ws.example.com/api/2.0/preview/scim/v2/Me"
    assert request.headers["Authorization"] == "Bearer tok"


def test_mint_pg_password_posts_the_endpoint_name(monkeypatch):
    calls = _capture_urlopen(monkeypatch, {"token": "pg-tok", "expire_time": "soon"})
    token = quarantine_fetch.mint_pg_password(
        "https://ws.example.com", "ws-tok", "projects/p/branches/b/endpoints/e"
    )
    assert token == "pg-tok"
    request = calls[0]
    assert request.full_url == "https://ws.example.com/api/2.0/postgres/credentials"
    assert json.loads(request.data) == {"endpoint": "projects/p/branches/b/endpoints/e"}
    assert request.headers["Authorization"] == "Bearer ws-tok"


def test_parse_rows_reads_psql_csv():
    text = (
        'test_id,reason\ntests/test_a.py::T::case[x],"said ""2 of 10"" runs"\ntests/test_b.py::t,\n'
    )
    assert quarantine_fetch.parse_rows(text) == [
        {"test_id": "tests/test_a.py::T::case[x]", "reason": 'said "2 of 10" runs'},
        {"test_id": "tests/test_b.py::t", "reason": "no reason recorded"},
    ]


def test_parse_rows_empty_and_bare_output():
    assert quarantine_fetch.parse_rows("") == []
    assert quarantine_fetch.parse_rows("test_id,reason\n") == []


def _fake_psql(monkeypatch, stdout="", returncode=0):
    calls = {}

    def fake_run(command, input, capture_output, text, timeout, env, check):  # noqa: A002
        calls.update(command=command, input=input, env=env, timeout=timeout)
        return subprocess.CompletedProcess(command, returncode, stdout, "boom")

    monkeypatch.setattr(quarantine_fetch.subprocess, "run", fake_run)
    return calls


def test_run_query_passes_repo_as_a_psql_variable(monkeypatch):
    calls = _fake_psql(monkeypatch, stdout="test_id,reason\ntests/t.py::a,3/10 failed\n")
    env = {
        "LAKEBASE_PG_HOST": "pg.example.com",
        "LAKEBASE_PG_DATABASE": "databricks_postgres",
        "QUARANTINE_TABLE": "quarantined_tests",
        "QUARANTINE_REPO": "databricks/unity-gateway",
    }
    rows = quarantine_fetch.run_query(env, "app-uuid", "pg-tok")
    assert rows == [{"test_id": "tests/t.py::a", "reason": "3/10 failed"}]
    command = calls["command"]
    assert command[0] == "psql" and "--csv" in command
    assert command[command.index("--host") + 1] == "pg.example.com"
    assert command[command.index("--dbname") + 1] == "databricks_postgres"
    assert command[command.index("--username") + 1] == "app-uuid"
    assert "--command" not in command  # :'var' only expands in stdin input, not -c
    assert ":'repo'" in calls["input"] and "databricks/unity-gateway" not in calls["input"]
    assert calls["env"]["PGPASSWORD"] == "pg-tok"


def test_run_query_raises_on_psql_failure(monkeypatch):
    _fake_psql(monkeypatch, stdout="", returncode=2)
    with pytest.raises(ValueError, match="psql exited 2: boom"):
        quarantine_fetch.run_query(
            {
                "LAKEBASE_PG_HOST": "pg.example.com",
                "LAKEBASE_PG_DATABASE": "db",
                "QUARANTINE_TABLE": "t",
                "QUARANTINE_REPO": "o/r",
            },
            "u",
            "p",
        )


def test_fetch_prints_the_identity_and_passes_it_to_psql(monkeypatch, capsys):
    _capture_urlopen(
        monkeypatch,
        {"userName": "app-uuid"},  # the Me call; the credential POST is patched below
    )
    monkeypatch.setattr(quarantine_fetch, "mint_workspace_token", lambda _env: "ws-tok")
    monkeypatch.setattr(quarantine_fetch, "mint_pg_password", lambda _b, _t, _e: "pg-tok")
    calls = _fake_psql(monkeypatch, stdout="test_id,reason\n")
    env = {
        "LAKEBASE_WORKSPACE_HOST": "ws.example.com",
        "LAKEBASE_ENDPOINT": "projects/p/endpoints/e",
        "LAKEBASE_PG_HOST": "pg.example.com",
        "LAKEBASE_PG_DATABASE": "db",
        "QUARANTINE_TABLE": "t",
        "QUARANTINE_REPO": "o/r",
    }
    assert quarantine_fetch.fetch(env) == []
    out = capsys.readouterr().out
    assert "CI identity app-uuid on ws.example.com" in out
    assert calls["command"][calls["command"].index("--username") + 1] == "app-uuid"


def test_fetch_without_credentials_raises_so_main_fails_open(tmp_path, monkeypatch, capsys):
    for name in ("DATABRICKS_BEARER", "DATABRICKS_CLIENT_ID", "DATABRICKS_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    output = tmp_path / "q.json"
    assert quarantine_fetch.main([str(output)]) == 0
    assert json.loads(output.read_text()) == {"tests": []}
    assert "continuing with none" in capsys.readouterr().out


def test_main_fails_open_on_network_error(tmp_path, monkeypatch):
    for name in (
        "LAKEBASE_WORKSPACE_HOST",
        "LAKEBASE_ENDPOINT",
        "LAKEBASE_PG_HOST",
        "LAKEBASE_PG_DATABASE",
        "QUARANTINE_TABLE",
        "QUARANTINE_REPO",
    ):
        monkeypatch.setenv(name, name)
    monkeypatch.setenv("DATABRICKS_BEARER", "tok")

    def boom(*_args, **_kwargs):
        raise OSError("unreachable")

    monkeypatch.setattr(quarantine_fetch.urllib.request, "urlopen", boom)
    output = tmp_path / "q.json"
    assert quarantine_fetch.main([str(output)]) == 0
    assert json.loads(output.read_text()) == {"tests": []}


def test_disabled_writes_empty_list(tmp_path):
    output = tmp_path / "q.json"
    assert quarantine_fetch.main([str(output), "--disabled"]) == 0
    assert json.loads(output.read_text()) == {"tests": []}


def _run_inner(tmp_path, quarantine_file):
    """Run a throwaway suite with the plugin loaded in a fresh pytest process."""
    (tmp_path / "test_inner.py").write_text(
        textwrap.dedent(
            """
            import pytest

            class TestK:
                @pytest.mark.parametrize("v", ["a", "b"])
                def test_case(self, v):
                    assert True

            def test_plain():
                assert True
            """
        )
    )
    env = {"PATH": "", "UG_QUARANTINE_FILE": str(quarantine_file)} if quarantine_file else {}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.quarantine", "-p", "no:cacheprovider",
         "-n", "0", "-rs", "-q", str(tmp_path / "test_inner.py"), "--rootdir", str(tmp_path)],
        capture_output=True, text=True, cwd=REPO_ROOT, env={**_base_env(), **env}, check=False,
    )  # fmt: skip


def _base_env():
    import os

    return {k: v for k, v in os.environ.items() if k != "UG_QUARANTINE_FILE"} | {
        "PYTHONPATH": str(REPO_ROOT)
    }


def test_plugin_skips_only_listed_ids(tmp_path):
    ids = ["test_inner.py::TestK::test_case[a]"]
    listing = tmp_path / "q.json"
    listing.write_text(json.dumps({"tests": [{"test_id": ids[0], "reason": "3/10 failed"}]}))
    result = _run_inner(tmp_path, listing)
    assert "2 passed, 1 skipped" in result.stdout, result.stdout
    assert "quarantined (flaky): 3/10 failed" in result.stdout


def test_plugin_ignores_missing_or_corrupt_file(tmp_path):
    corrupt = tmp_path / "q.json"
    corrupt.write_text("{not json")
    assert "3 passed" in _run_inner(tmp_path, corrupt).stdout
    assert "3 passed" in _run_inner(tmp_path, tmp_path / "absent.json").stdout
    assert "3 passed" in _run_inner(tmp_path, None).stdout


# --- Every pytest root: canonical ids, plugin loading, integration skip policy ---------------


def _junit(tmp_path, skips):
    cases = "".join(
        f'<testcase classname="t" name="n{i}"><skipped message="{message}"/></testcase>'
        for i, message in enumerate(skips)
    )
    path = tmp_path / "junit.xml"
    path.write_text(f'<testsuites><testsuite tests="{len(skips)}">{cases}</testsuite></testsuites>')
    return path


def test_integration_runner_tolerates_only_quarantine_skips(tmp_path):
    from scripts.run_integration import require_only_quarantine_skips

    quarantined = "quarantined (flaky): 3/10"
    assert require_only_quarantine_skips(_junit(tmp_path, [quarantined] * 2), 2) == 2
    assert require_only_quarantine_skips(_junit(tmp_path, []), 0) == 0
    with pytest.raises(RuntimeError, match="skipped"):
        require_only_quarantine_skips(_junit(tmp_path, [quarantined, "needs a binary"]), 2)
    with pytest.raises(RuntimeError, match="skipped"):
        require_only_quarantine_skips(_junit(tmp_path, ["quarantined by hand"]), 1)


def test_integration_runner_forwards_the_list(monkeypatch, tmp_path):
    from scripts.run_integration import quarantine_list_path

    listing = tmp_path / "quarantine" / "quarantine.json"
    listing.parent.mkdir()
    listing.write_text("{}")
    monkeypatch.delenv("UG_QUARANTINE_FILE", raising=False)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    assert quarantine_list_path() == str(listing)
    monkeypatch.setenv("UG_QUARANTINE_FILE", "/explicit.json")
    assert quarantine_list_path() == "/explicit.json"
    monkeypatch.delenv("UG_QUARANTINE_FILE")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path / "none"))
    assert quarantine_list_path() is None


def _make_repo(tmp_path):
    """A throwaway repo shaped like this one, with a test in each pytest root."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    for suite in ("integration", "e2e_cuj"):
        directory = tmp_path / "tests" / suite
        directory.mkdir(parents=True)
        (directory / "pytest.ini").write_text("[pytest]\ntestpaths = .\n")
        (directory / "test_x.py").write_text("def test_a():\n    pass\n")
    unit = tmp_path / "tests" / "test_unit.py"
    unit.write_text("class TestK:\n    def test_a(self):\n        pass\n")
    return tmp_path


@pytest.mark.parametrize(
    ("suite_args", "test_id"),
    [
        (["-c", "tests/integration/pytest.ini", "--confcutdir=tests/integration",
          "tests/integration"], "tests/integration/test_x.py::test_a"),
        (["-c", "tests/e2e_cuj/pytest.ini", "--confcutdir=tests/e2e_cuj", "tests/e2e_cuj"],
         "tests/e2e_cuj/test_x.py::test_a"),
        (["tests/test_unit.py"], "tests/test_unit.py::TestK::test_a"),
    ],
)  # fmt: skip
def test_canonical_id_is_repo_relative_under_every_root(tmp_path, suite_args, test_id):
    repo = _make_repo(tmp_path)
    listing = tmp_path / "q.json"
    listing.write_text(json.dumps({"tests": [{"test_id": test_id, "reason": "r"}]}))
    env = _base_env() | {"UG_QUARANTINE_FILE": str(listing)}
    # Run from a different cwd, as run_integration does, to prove ids ignore it.
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.quarantine", "-p", "no:cacheprovider",
         "-n", "0", "-rs", "-q", *suite_args],
        capture_output=True, text=True, cwd=repo, env=env, check=False,
    )  # fmt: skip
    assert "1 skipped" in result.stdout, result.stdout + result.stderr
    assert "quarantined (flaky): r" in result.stdout


def test_real_conftests_load_the_plugin():
    # Each isolated root's own conftest must register the plugin (the root conftest does not apply).
    for path in ("tests/integration/conftest.py", "tests/e2e_cuj/conftest.py"):
        assert 'import_plugin("tests.quarantine")' in (REPO_ROOT / path).read_text()
    assert "tests.quarantine" in (REPO_ROOT / "conftest.py").read_text()
