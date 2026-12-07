"""Offline file-safety and subprocess-boundary checks; no native inference claimed."""

import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import codex_desktop_routing_probe as probe


@pytest.fixture
def installation(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    home.mkdir()
    owner = home / probe.OWNER_NAME
    args = SimpleNamespace(
        workspace="https://workspace.example",
        workspace_id=None,
        profile="chosen-oauth-profile",
        ug_binary=Path(sys.executable),
        model=["system.ai.gpt-6-luna", "system.ai.gpt-6-1-sol"],
        requested_model="system.ai.gpt-5-6-terra",
    )
    monkeypatch.setattr(probe, "ug_version", lambda binary: "1.2.3")
    monkeypatch.setenv("HOME", str(tmp_path))
    return home, owner, args


@pytest.mark.parametrize("existing", [False, True])
def test_install_merges_only_hooks_and_restore_preserves_exact_bytes_and_mode(
    installation, existing
):
    home, owner, args = installation
    hooks = home / "hooks.json"
    original = b'{ "unrelated": [1], "hooks": {"PreToolUse": [{"matcher":"Read","hooks":[]}], "Stop":[]} }\n'
    if existing:
        hooks.write_bytes(original)
        hooks.chmod(0o640)
    result = probe.install(args, home, owner)
    manifest = probe.load_manifest(owner)
    installed = json.loads(hooks.read_bytes())
    if existing:
        assert installed["unrelated"] == [1]
        assert installed["hooks"]["Stop"] == []
        assert installed["hooks"]["PreToolUse"][0] == {"matcher": "Read", "hooks": []}
    hook = installed["hooks"]["PreToolUse"][-1]
    assert hook["matcher"] == "Agent|.*spawn_agent$"
    command = shlex.split(hook["hooks"][0]["command"])
    assert command == [
        sys.executable,
        str(owner / "probe.py"),
        "_hook",
        "--codex-home",
        str(home),
        "--probe-dir",
        str(owner),
    ]
    assert (owner / "probe.py").read_bytes() == Path(probe.__file__).read_bytes()
    assert (owner / "hooks.original").read_bytes() == (original if existing else b"")
    (input_file,) = owner.glob("input-*.txt")
    value = input_file.read_text().strip()
    assert len(value) == 6 and value not in result["prompt"]
    assert manifest["marker"] in result["prompt"] and str(input_file) in result["prompt"]
    assert args.requested_model in result["prompt"]
    assert result["inference_verified"] is False
    assert probe.restore(home, owner) == {"state": "restored", "snapshot_retained": True}
    if existing:
        assert hooks.read_bytes() == original
        assert stat.S_IMODE(hooks.stat().st_mode) == 0o640
    else:
        assert not hooks.exists()
    assert (owner / "hooks.original").exists()


def test_existing_probe_is_never_overwritten(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    snapshot = (owner / "hooks.original").read_bytes()
    current = (home / "hooks.json").read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        probe.install(args, home, owner)
    assert (owner / "hooks.original").read_bytes() == snapshot
    assert (home / "hooks.json").read_bytes() == current


@pytest.mark.parametrize("edit", ["append", "delete", "symlink"])
def test_restore_refuses_later_edits_and_preserves_snapshot(installation, edit):
    home, owner, args = installation
    probe.install(args, home, owner)
    hooks = home / "hooks.json"
    if edit == "append":
        hooks.write_bytes(hooks.read_bytes() + b"\n")
    else:
        hooks.unlink()
        if edit == "symlink":
            hooks.symlink_to(owner / "hooks.original")
    snapshot = (owner / "hooks.original").read_bytes()
    with pytest.raises(ValueError):
        probe.restore(home, owner)
    assert (owner / "hooks.original").read_bytes() == snapshot
    assert probe.load_manifest(owner)["state"] == "installed"
    assert hooks.is_symlink() if edit == "symlink" else hooks.exists() == (edit == "append")


def test_restore_refuses_changed_permissions_or_wrong_codex_home(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    with pytest.raises(ValueError, match="different Codex home"):
        probe.restore(home.parent, owner)
    (home / "hooks.json").chmod(0o640)
    with pytest.raises(ValueError, match="changed after installation"):
        probe.restore(home, owner)
    assert (owner / "hooks.original").exists()


def test_install_refuses_edit_during_snapshot_preparation(installation, monkeypatch):
    home, owner, args = installation
    hooks = home / "hooks.json"
    original_write = probe.atomic_write

    def write_with_concurrent_edit(path, data, mode=0o600):
        original_write(path, data, mode)
        if path == owner / "manifest.json":
            hooks.write_text('{"new_user_setting":true}')

    monkeypatch.setattr(probe, "atomic_write", write_with_concurrent_edit)
    with pytest.raises(ValueError, match="changed during preparation"):
        probe.install(args, home, owner)
    assert json.loads(hooks.read_text()) == {"new_user_setting": True}
    assert (owner / "hooks.original").read_bytes() == b""


@pytest.mark.parametrize(
    "bad_hooks", [b"[]", b"not json", b'{"hooks":[]}', b'{"hooks":{"PreToolUse":{}}}']
)
def test_install_refuses_malformed_existing_hooks_without_writes(installation, bad_hooks):
    home, owner, args = installation
    (home / "hooks.json").write_bytes(bad_hooks)
    with pytest.raises(ValueError):
        probe.install(args, home, owner)
    assert (home / "hooks.json").read_bytes() == bad_hooks
    assert not owner.exists()


@pytest.mark.parametrize("bad_binary", [Path("relative/ug"), Path("/nonexistent/ug")])
def test_install_requires_pinned_existing_absolute_ug(installation, bad_binary):
    home, owner, args = installation
    args.ug_binary = bad_binary
    with pytest.raises(ValueError, match="absolute executable"):
        probe.install(args, home, owner)
    assert not owner.exists()


@pytest.mark.parametrize("field", ["message", "prompt", "description"])
def test_only_marked_spawn_invokes_production_with_original_bytes_and_explicit_profile(
    installation,
    monkeypatch,
    field,
):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    assignment = f"Private task {marker}; secret-prompt-do-not-record"
    payload = {
        "session_id": "root",
        "tool_use_id": "call",
        "tool_name": "functions.spawn_agent",
        "tool_input": {field: assignment, "model": "system.ai.gpt-5-6-terra"},
    }
    data = (json.dumps(payload, indent=1) + "\n").encode()
    output = b' {"hookSpecificOutput":{"updatedInput":{"model":"gpt-6-luna","message":"secret-output-do-not-record"}}} \n'
    calls = []

    def run(command, actual_input, environment):
        calls.append((command, actual_input, environment))
        return 0, output, None

    monkeypatch.setattr(probe, "run_production", run)
    for name, value in {
        "ENABLE_SMART_ROUTING_V2": "0",
        "ENABLE_SMART_ROUTER_ORCHESTRATOR": "1",
        "UCODE_SESSION_ENV_FILE": "/parent/session",
        "UCODE_SMART_ROUTER_PYTHON": "/parent/python",
        "SMART_ROUTER_CONFIG_VERSION": "subagent_orch_v0",
        "SMART_ROUTER_NAME": "parent-recipe",
    }.items():
        monkeypatch.setenv(name, value)
    assert probe.route_hook(data, home, owner) == (0, output)
    command, received, environment = calls[0]
    assert command == [
        str(args.ug_binary),
        "codex-router-hook",
        "route-subagent",
        "--host",
        args.workspace,
        "--profile",
        args.profile,
        "--model",
        args.model[0],
        "--model",
        args.model[1],
    ]
    assert "--use-pat" not in command
    assert received == data
    assert environment["SMART_ROUTER_CONFIG_VERSION"] == "subagent_only_v1"
    assert not any(
        key in environment
        for key in (
            "ENABLE_SMART_ROUTING_V2",
            "UCODE_SESSION_ENV_FILE",
            "UCODE_SMART_ROUTER_PYTHON",
            "SMART_ROUTER_NAME",
        )
    )
    result = probe.status(home, owner)
    receipt = result["receipts"][0]
    assert receipt["assignment_sha256"] == probe.digest(assignment.encode())
    assert receipt["updated_model"] == "gpt-6-luna"
    assert receipt.get("originator") is None
    assert result["inference_verified"] is False
    assert "secret-prompt" not in json.dumps(result) and "secret-output" not in json.dumps(result)
    assert assignment not in next(owner.glob("receipt-*.json")).read_text()


@pytest.mark.parametrize("scenario", ["unrelated", "name-only", "not-spawn", "restored"])
def test_unrelated_calls_never_start_production_or_auth(installation, monkeypatch, scenario):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    payload = {"tool_name": "spawn_agent", "tool_input": {"message": "Unrelated task"}}
    if scenario == "name-only":
        payload["tool_input"]["task_name"] = marker
    elif scenario == "not-spawn":
        payload = {"tool_name": "Read", "tool_input": {"message": marker}}
    elif scenario == "restored":
        payload["tool_input"]["message"] = marker
        probe.restore(home, owner)

    def unexpected(*args):
        pytest.fail("Unrelated call invoked production/auth")

    monkeypatch.setattr(probe, "run_production", unexpected)
    assert probe.route_hook(json.dumps(payload).encode(), home, owner) == (0, b"{}")
    assert not list(owner.glob("receipt-*.json"))


def test_receipt_failure_cannot_replace_production_output(installation, monkeypatch):
    home, owner, args = installation
    probe.install(args, home, owner)
    payload = {
        "tool_name": "spawn_agent",
        "tool_input": {"message": probe.load_manifest(owner)["marker"]},
    }
    monkeypatch.setattr(
        probe, "run_production", lambda *args: (7, b"exact production output", None)
    )

    def unavailable(*args):
        raise PermissionError("receipt inaccessible")

    monkeypatch.setattr(probe, "write_receipt", unavailable)
    assert probe.route_hook(json.dumps(payload).encode(), home, owner) == (
        7,
        b"exact production output",
    )


def test_status_emits_only_correlated_decision_fields(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    receipt = {
        "session_id": "root",
        "tool_use_id": "call",
        "assignment_sha256": "a" * 64,
        "assignment_length": 12,
    }
    probe.write_receipt(owner, receipt)
    decision = {
        "session_id": "root",
        "tool_use_id": "call",
        "task_sha256": "a" * 64,
        "task_length": 12,
        "decision_id": "decision",
        "router_model": "system.ai.gpt-6-luna",
        "requested_model": "gpt-6-luna",
        "rationale": "secret-rationale",
        "task_name": "secret-prompt",
        "token": "secret-token",
    }
    directory = home.parent / ".ucode"
    directory.mkdir(exist_ok=True)
    (directory / "codex-smart-routing-decisions.jsonl").write_text(
        json.dumps(decision) + "\n" + json.dumps({**decision, "session_id": "other"}) + "\n"
    )
    result = probe.status(home, owner)
    assert len(result["decisions"]) == 1
    assert result["decisions"][0]["router_model"] == "system.ai.gpt-6-luna"
    assert "secret-" not in json.dumps(result)
    assert args.profile not in json.dumps(result) and args.workspace not in json.dumps(result)


def test_originator_requires_readable_matching_native_metadata_under_codex_home(installation):
    home, owner, args = installation
    sessions = home / "sessions"
    sessions.mkdir()
    transcript = sessions / "rollout.jsonl"
    transcript.write_text(
        json.dumps(
            {
                "type": "session_meta",
                "payload": {
                    "id": "root",
                    "originator": "Codex Desktop",
                    "model_provider": "Databricks",
                    "secret": "never-return",
                },
            }
        )
        + "\n"
    )
    payload = {"session_id": "root", "transcript_path": str(transcript)}
    assert probe.transcript_metadata(payload, home) == {
        "originator": "Codex Desktop",
        "model_provider": "Databricks",
    }
    assert probe.transcript_metadata({**payload, "session_id": "other"}, home) == {}
    external = home.parent / "external.jsonl"
    external.write_bytes(transcript.read_bytes())
    assert probe.transcript_metadata({**payload, "transcript_path": str(external)}, home) == {}


def test_receipts_are_bounded(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    for index in range(probe.MAX_RECEIPTS + 3):
        probe.write_receipt(owner, {"returncode": index})
    assert len(list(owner.glob("receipt-*.json"))) == probe.MAX_RECEIPTS
    assert probe.status(home, owner)["receipt_limit_reached"] is True


def test_status_handles_pending_receipt_without_dumping_unexpected_data(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    (owner / "receipt-000.json").touch()
    probe.write_receipt(
        owner,
        {
            "updated_model": {"token": "private"},
            "unknown": "private",
            "originator": {"token": "private"},
            "returncode": "private",
        },
    )
    result = probe.status(home, owner)
    assert result["pending_receipts"] == 1
    assert "private" not in json.dumps(result)


def test_run_production_forwards_bytes_through_bounded_real_subprocess():
    command = [
        sys.executable,
        "-I",
        "-c",
        "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
    ]
    data = b" \nunchanged bytes\xc3\xa9\n"
    assert probe.run_production(command, data, dict(os.environ)) == (0, data, None)


def test_standalone_status_uses_no_test_or_application_imports(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    process = subprocess.run(
        [sys.executable, "-I", str(owner / "probe.py"), "status", "--codex-home", str(home)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert json.loads(process.stdout)["state"] == "installed"


def test_version_validation_uses_only_pinned_binary_version_command(tmp_path, monkeypatch):
    calls = []

    def version_command(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, b"1.2.3\n", b"private diagnostics")

    monkeypatch.setattr(probe.subprocess, "run", version_command)
    binary = tmp_path / "ug"
    assert probe.ug_version(binary) == "1.2.3"
    assert calls[0][0] == [str(binary), "--version"]
    assert calls[0][1]["timeout"] == 10
