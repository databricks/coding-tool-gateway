"""CI observer setup uses native plugin commands and keeps failure artifacts content-free."""

import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

observer = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts/cowork-inference/install-observer.py")
)


def test_installer_scopes_native_commands_to_the_existing_cowork_account(tmp_path, monkeypatch):
    accounts = tmp_path / "sessions/account/org"
    accounts.mkdir(parents=True)
    (accounts / "cowork_account_settings.json").write_text("{}")
    calls = []
    # Native Desktop registration is external; exercise the real installer/file writer.
    monkeypatch.setattr(observer["shutil"], "which", lambda _: "/pinned/claude")
    monkeypatch.setattr(observer["tempfile"], "mkdtemp", lambda **kw: str(tmp_path / "source"))
    monkeypatch.setattr(
        observer["process"],
        "run",
        lambda args, **kw: (
            calls.append((args, kw)) or SimpleNamespace(returncode=0, stdout='{"outcome":"ok"}')
        ),
    )
    observer["install"](tmp_path / "sessions", tmp_path / "evidence")
    assert len(calls) == 2
    assert calls[0][0][1:4] == ["plugin", "marketplace", "add"]
    assert calls[1][0][1:3] == ["plugin", "install"]
    assert all(kw["env"]["CLAUDE_CONFIG_DIR"] == str(accounts) for _, kw in calls)
    assert all(args[-2:] == ["--cowork", "--json"] for args, _ in calls)
    config = json.loads((tmp_path / "source/observer/observer.json").read_text())
    assert config == {"outputDirectory": str(tmp_path / "evidence/events")}


def test_missing_account_keeps_a_safe_diagnostic_without_failing_the_task(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("DATABRICKS_BEARER", "private credential")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "install-observer",
            "--sessions-root",
            str(tmp_path / "missing"),
            "--evidence",
            str(tmp_path / "evidence"),
        ],
    )
    observer["main"]()
    text = (tmp_path / "evidence/installation.json").read_text()
    assert json.loads(text)["installed"] is False
    assert json.loads(text)["errorType"] == "RuntimeError"
    assert "private" not in text and "DATABRICKS_BEARER" not in text
