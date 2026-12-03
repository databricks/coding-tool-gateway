from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from scripts import quarantine_fetch

REPO_ROOT = Path(__file__).resolve().parent.parent


def _response(rows, state="SUCCEEDED"):
    return {"status": {"state": state}, "result": {"data_array": rows}}


def test_parse_response_returns_id_and_reason():
    rows = [["tests/test_a.py::T::case[x]", "3/10 failed"], ["tests/test_b.py::t", None]]
    assert quarantine_fetch.parse_response(_response(rows)) == [
        {"test_id": "tests/test_a.py::T::case[x]", "reason": "3/10 failed"},
        {"test_id": "tests/test_b.py::t", "reason": "no reason recorded"},
    ]


def test_parse_response_empty_result_is_empty_list():
    assert quarantine_fetch.parse_response({"status": {"state": "SUCCEEDED"}}) == []


def test_parse_response_rejects_unfinished_statement():
    with pytest.raises(ValueError):
        quarantine_fetch.parse_response(_response([], state="FAILED"))


def test_build_request_is_parameterized():
    request = quarantine_fetch.build_request("ws.example.com/?o=1", "tok", "wh", "c.s.t", "o/r")
    body = json.loads(request.data)
    assert request.full_url == "https://ws.example.com/api/2.0/sql/statements"
    assert body["parameters"] == [{"name": "repo", "value": "o/r", "type": "STRING"}]
    assert ":repo" in body["statement"] and "o/r" not in body["statement"]


def test_fetch_without_credentials_raises_so_main_fails_open(tmp_path, monkeypatch, capsys):
    for name in ("QUARANTINE_HOST", "QUARANTINE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    output = tmp_path / "q.json"
    assert quarantine_fetch.main([str(output)]) == 0
    assert json.loads(output.read_text()) == {"tests": []}
    assert "continuing with none" in capsys.readouterr().out


def test_main_fails_open_on_network_error(tmp_path, monkeypatch):
    monkeypatch.setenv("QUARANTINE_HOST", "https://ws.invalid")
    monkeypatch.setenv("QUARANTINE_TOKEN", "tok")
    monkeypatch.setenv("QUARANTINE_WAREHOUSE_ID", "wh")
    monkeypatch.setenv("QUARANTINE_TABLE", "c.s.t")
    monkeypatch.setenv("QUARANTINE_REPO", "o/r")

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
