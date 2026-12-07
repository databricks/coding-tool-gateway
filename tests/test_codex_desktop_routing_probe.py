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


@pytest.mark.parametrize("scenario", ["unrelated", "not-spawn", "restored"])
def test_unrelated_calls_never_start_production_or_auth(installation, monkeypatch, scenario):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    payload = {"tool_name": "spawn_agent", "tool_input": {"message": "Unrelated task"}}
    if scenario == "not-spawn":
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


def write_native_rollout(home, filename, session_id, records, parent_id=None):
    directory = home / "sessions/2026/12/07"
    directory.mkdir(parents=True, exist_ok=True)
    metadata = {"id": session_id, "originator": "Codex Desktop", "model_provider": "Databricks"}
    if parent_id:
        metadata["source"] = {"subagent": {"thread_spawn": {"parent_thread_id": parent_id}}}
    path = directory / filename
    path.write_text(
        "\n".join(
            json.dumps(record)
            for record in [
                {"type": "session_meta", "payload": metadata},
                *records,
            ]
        )
        + "\n"
    )
    return path


def native_record(kind, **payload):
    return {"type": kind, "payload": payload}


@pytest.mark.parametrize(
    "name", ["spawn_agent", "multi_agent_v1.spawn_agent", "functions.spawn_agent"]
)
def test_diagnose_reports_correlated_native_call_without_exposing_content(installation, name):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    write_native_rollout(
        home,
        "rollout-parent.jsonl",
        "parent",
        [
            native_record(
                "turn_context",
                turn_id="turn",
                model="system.ai.gpt-5-6-sol",
                multi_agent_version="v1",
            ),
            native_record(
                "event_msg", type="user_message", message=f"Delegate {marker}; private-prompt"
            ),
            native_record(
                "response_item",
                type="function_call",
                call_id="spawn",
                name=name,
                arguments=json.dumps(
                    {"message": f"Read {marker}; private-assignment", "model": args.requested_model}
                ),
            ),
            native_record(
                "response_item",
                type="function_call_output",
                call_id="other",
                output="private-output",
            ),
            native_record(
                "response_item",
                type="function_call_output",
                call_id="spawn",
                status="failed",
                output=f"Error: model {args.requested_model} is not available. private-token",
            ),
            native_record("event_msg", type="task_complete", last_agent_message="private-answer"),
        ],
    )
    result = probe.diagnose(home, owner)
    assert result["marker_matching_parent_found"] is True
    (parent,) = result["parents"]
    assert parent["session_id"] == "parent" and parent["originator"] == "Codex Desktop"
    assert parent["observed_context_models"] == ["system.ai.gpt-5-6-sol"]
    (call,) = parent["tool_events"]
    assert call["tool_name"] == name and call["supplied_model"] == args.requested_model
    assert call["expected_hook_name"] == "spawn_agent"
    assert call["response_status"] == "failed"
    assert call["error_classification"] == "reported_model_unavailable"
    assert call["probe_guard_matches_visible_arguments"] is True
    assert result["inference_verified"] is False
    assert "private-" not in json.dumps(result)


def test_diagnose_does_not_treat_assistant_prose_as_native_invocation(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    write_native_rollout(
        home,
        "rollout-parent.jsonl",
        "parent",
        [
            native_record("event_msg", type="user_message", message=f"Delegate {marker}"),
            native_record(
                "event_msg",
                type="task_complete",
                last_agent_message="The model is unavailable; I could not create the child",
            ),
        ],
    )
    result = probe.diagnose(home, owner)
    assert result["parents"][0]["tool_events"] == []
    assert result["children"] == []
    assert "reported_model_unavailable" not in json.dumps(result)


def test_diagnose_distinguishes_items_and_outer_code_from_spawn_execution(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    write_native_rollout(
        home,
        "rollout-parent.jsonl",
        "parent",
        [
            native_record("event_msg", type="user_message", message=marker),
            native_record(
                "response_item",
                type="function_call",
                call_id="items",
                name="multi_agent_v1.spawn_agent",
                arguments=json.dumps(
                    {"items": [{"type": "text", "text": marker}], "model": args.requested_model}
                ),
            ),
            native_record(
                "response_item",
                type="function_call",
                call_id="outer",
                name="exec",
                arguments=json.dumps(
                    {"code": f"await tools.spawn_agent({marker!r}); private-code"}
                ),
            ),
            native_record(
                "response_item",
                type="function_call",
                call_id="redacted",
                name="spawn_agent",
                arguments="[plaintext arguments]",
            ),
        ],
    )
    items, outer, redacted = probe.diagnose(home, owner)["parents"][0]["tool_events"]
    assert (
        items["marker_in_items"] is True and items["probe_guard_matches_visible_arguments"] is False
    )
    assert outer["is_spawn_tool"] is False and outer["expected_hook_name"] is None
    assert outer["supplied_model"] is None
    assert redacted["arguments_representation"] == "unavailable_or_redacted"
    assert redacted["probe_guard_matches_visible_arguments"] is None


def test_diagnose_limits_calls_to_marker_turn_and_links_children_by_parent(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    write_native_rollout(
        home,
        "rollout-parent.jsonl",
        "parent",
        [
            native_record("event_msg", type="user_message", message=marker),
            native_record(
                "turn_context",
                turn_id="parent-turn",
                model="system.ai.gpt-5-6-sol",
                multi_agent_version="v2",
            ),
            native_record(
                "response_item",
                type="function_call",
                call_id="wanted",
                name="spawn_agent",
                arguments="{}",
            ),
            native_record("event_msg", type="user_message", message="unrelated"),
            native_record(
                "response_item",
                type="function_call",
                call_id="other",
                name="spawn_agent",
                arguments="{}",
            ),
        ],
    )
    write_native_rollout(
        home,
        "rollout-child.jsonl",
        "child",
        [
            native_record("turn_context", turn_id="parent-turn", model="system.ai.gpt-5-6-sol"),
            native_record("turn_context", turn_id="child-turn", model="gpt-6-luna"),
        ],
        parent_id="parent",
    )
    write_native_rollout(
        home,
        "rollout-unrelated.jsonl",
        "unrelated-child",
        [
            native_record("event_msg", type="user_message", message=marker),
        ],
        parent_id="another-parent",
    )
    result = probe.diagnose(home, owner)
    assert len(result["parents"]) == 1
    assert [call["call_id"] for call in result["parents"][0]["tool_events"]] == ["wanted"]
    assert result["children"][0]["session_id"] == "child" and len(result["children"]) == 1
    assert result["children"][0]["may_include_inherited_history"] is True
    assert result["children"][0]["observed_context_models"] == [
        "gpt-6-luna",
        "system.ai.gpt-5-6-sol",
    ]


def test_diagnose_is_read_only_and_reports_missing_rollout(installation, monkeypatch):
    home, owner, args = installation
    probe.install(args, home, owner)
    before = {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}

    def forbidden(*args, **kwargs):
        pytest.fail("Read-only diagnosis attempted a write or subprocess")

    monkeypatch.setattr(probe, "atomic_write", forbidden)
    monkeypatch.setattr(probe, "run_production", forbidden)
    result = probe.diagnose(home, owner)
    assert result["no_match_reason"] == "rollout_directory_missing"
    assert result["marker_matching_parent_found"] is False
    assert before == {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def test_diagnose_scan_limits_cannot_be_mistaken_for_absence(installation, monkeypatch):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    write_native_rollout(
        home,
        "rollout-a.jsonl",
        "wanted",
        [native_record("event_msg", type="user_message", message=marker)],
    )
    write_native_rollout(home, "rollout-z.jsonl", "newer", [])
    monkeypatch.setattr(probe, "DIAGNOSE_FILE_LIMIT", 1)
    result = probe.diagnose(home, owner)
    assert result["files_read"] == 1 and result["scan_limited_or_partial"] is True
    assert result["marker_matching_parent_found"] is False


def test_diagnose_runs_from_updated_source_without_overwriting_installed_copy(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    installed = (owner / "probe.py").read_bytes()
    result = subprocess.run(
        [sys.executable, "-I", probe.__file__, "diagnose", "--codex-home", str(home)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert json.loads(result.stdout)["marker_matching_parent_found"] is False
    assert (owner / "probe.py").read_bytes() == installed


@pytest.mark.parametrize(
    ("message", "encoding"),
    [
        ("gAAAAABprivateciphertext0123==", "fernet_like"),
        ("[plaintext arguments]", "redacted_placeholder"),
        ('"private encoded assignment"', "json_encoded_string"),
        ('{"text":"private encoded assignment"}', "json_encoded_object"),
        ({"text": "private structured assignment"}, None),
        (None, None),
    ],
)
def test_tagged_observer_records_structure_before_skipping_encoded_or_missing_text(
    installation,
    monkeypatch,
    message,
    encoding,
):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    payload = {
        "session_id": "parent",
        "tool_use_id": "call",
        "tool_name": "collaborationspawn_agent",
        "tool_input": {"task_name": marker, "message": message, "model": None},
    }

    def forbidden(*args):
        pytest.fail("Encoded or missing assignment started production/auth")

    monkeypatch.setattr(probe, "run_production", forbidden)
    assert probe.route_hook(json.dumps(payload).encode(), home, owner) == (0, b"{}")
    (receipt,) = probe.status(home, owner)["receipts"]
    assert receipt["hook_invoked"] is True and receipt["production_attempted"] is False
    assert receipt["phase"] == "skipped_no_plaintext_candidate"
    assert receipt["scope_matches"] == ["task_name"]
    assert receipt["argument_structure"]["message"].get("encoding") == encoding
    assert receipt["assignment_sha256"] is None and receipt["assignment_length"] is None
    assert "private" not in json.dumps(receipt)


def test_task_name_tag_selects_real_assignment_without_inserting_marker(installation, monkeypatch):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    assignment = "Read the requested local file with a tool."
    payload = {
        "session_id": "parent",
        "tool_use_id": "call",
        "tool_name": "spawn_agent",
        "tool_input": {"task_name": marker, "message": assignment},
    }
    data = json.dumps(payload, indent=2).encode()
    output = b'{"hookSpecificOutput":{"updatedInput":{"model":"gpt-6-luna"}}}'

    def run(command, received, environment):
        (observed,) = probe.status(home, owner)["receipts"]
        assert observed["hook_invoked"] is True
        assert observed["phase"] == "forwarding_to_ug"
        assert observed["updated_model"] is None
        assert received == data
        assert json.loads(received)["tool_input"]["message"] == assignment
        assert marker not in assignment
        assert "--profile" in command and "--use-pat" not in command
        return 0, output, None

    monkeypatch.setattr(probe, "run_production", run)
    assert probe.route_hook(data, home, owner) == (0, output)
    (returned,) = probe.status(home, owner)["receipts"]
    assert returned["phase"] == "production_returned"
    assert returned["updated_model"] == "gpt-6-luna"
    assert returned["assignment_sha256"] == probe.digest(assignment.encode())


def test_diagnose_classifies_argument_structure_and_empty_encryption_metadata(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    marker = probe.load_manifest(owner)["marker"]
    write_native_rollout(
        home,
        "rollout-parent.jsonl",
        "parent",
        [
            native_record("event_msg", type="user_message", message=marker),
            native_record(
                "response_item",
                type="function_call",
                call_id="encoded",
                name="collaboration.spawn_agent",
                encrypted_function_args=[],
                arguments=json.dumps(
                    {"task_name": marker, "message": "gAAAAABprivatecipher==", "model": None}
                ),
            ),
            native_record(
                "response_item",
                type="function_call",
                call_id="text",
                name="collaboration.spawn_agent",
                arguments=json.dumps(
                    {"task_name": marker, "message": "Actual task without marker"}
                ),
            ),
        ],
    )
    encoded, text = probe.diagnose(home, owner)["parents"][0]["tool_events"]
    assert encoded["encrypted_arguments_state"] == "empty_array"
    assert encoded["encrypted_arguments_present"] is False
    assert encoded["argument_structure"]["message"] == {"type": "string", "encoding": "fernet_like"}
    assert encoded["argument_structure"]["model"] == {"type": "null"}
    assert encoded["probe_scope_matches_visible_arguments"] is True
    assert encoded["probe_guard_matches_visible_arguments"] is False
    assert text["encrypted_arguments_state"] == "absent"
    assert text["probe_guard_matches_visible_arguments"] is True
    assert "privatecipher" not in json.dumps(encoded)


def test_status_drops_unrecognized_structural_metadata(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    probe.write_receipt(
        owner,
        {
            "argument_structure": {
                "message": {
                    "type": "string",
                    "encoding": "private-value",
                    "content": "private-text",
                },
                "token": {"type": "private-secret"},
            },
            "phase": "private-phase",
            "scope_matches": ["task_name", "private-scope"],
        },
    )
    (receipt,) = probe.status(home, owner)["receipts"]
    assert receipt["argument_structure"] == {"message": {"type": "string"}}
    assert receipt["scope_matches"] == ["task_name"]
    assert "private" not in json.dumps(receipt)


@pytest.mark.parametrize("legacy", [False, True])
def test_observer_upgrade_and_rollback_preserve_original_hooks_and_manifest(
    installation, monkeypatch, legacy
):
    home, owner, args = installation
    original_hooks = b'{ "hooks": {"Stop": []} }\n'
    (home / "hooks.json").write_bytes(original_hooks)
    probe.install(args, home, owner)
    old_observer = b"print('previous observer')\n"
    (owner / "probe.py").write_bytes(old_observer)
    manifest = probe.load_manifest(owner)
    if legacy:
        del manifest["observer_sha256"]
        monkeypatch.setattr(probe, "LEGACY_OBSERVER_HASHES", {probe.digest(old_observer)})
    else:
        manifest["observer_sha256"] = probe.digest(old_observer)
    (owner / "manifest.json").write_bytes(probe.json_bytes(manifest))
    manifest_bytes = (owner / "manifest.json").read_bytes()
    hooks_bytes = (home / "hooks.json").read_bytes()
    assert probe.upgrade(home, owner)["observer_upgraded"] is True
    assert (owner / "probe.py").read_bytes() == Path(probe.__file__).read_bytes()
    assert (owner / "observer.before-upgrade.py").read_bytes() == old_observer
    assert (owner / "hooks.original").read_bytes() == original_hooks
    assert (owner / "manifest.json").read_bytes() == manifest_bytes
    assert (home / "hooks.json").read_bytes() == hooks_bytes
    assert probe.upgrade(home, owner, rollback=True)["observer_rolled_back"] is True
    assert (owner / "probe.py").read_bytes() == old_observer
    assert (owner / "manifest.json").read_bytes() == manifest_bytes
    assert (owner / "hooks.original").read_bytes() == original_hooks
    probe.restore(home, owner)
    assert (home / "hooks.json").read_bytes() == original_hooks


@pytest.mark.parametrize("changed", ["probe.py", "hooks.original", "hooks.json"])
def test_upgrade_refuses_changed_script_hooks_or_original_snapshot(installation, changed):
    home, owner, args = installation
    probe.install(args, home, owner)
    path = home / changed if changed == "hooks.json" else owner / changed
    path.write_bytes(b"concurrent user edit")
    with pytest.raises(ValueError):
        probe.upgrade(home, owner)
    assert path.read_bytes() == b"concurrent user edit"


def test_upgrade_refuses_unrecognized_legacy_observer(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    manifest = probe.load_manifest(owner)
    del manifest["observer_sha256"]
    (owner / "manifest.json").write_bytes(probe.json_bytes(manifest))
    (owner / "probe.py").write_bytes(b"arbitrary user script")
    with pytest.raises(ValueError, match="verified legacy copy"):
        probe.upgrade(home, owner)
    assert (owner / "probe.py").read_bytes() == b"arbitrary user script"


@pytest.mark.parametrize("changed", ["probe.py", "manifest.json", "hooks.json"])
def test_upgrade_rechecks_concurrent_edits_after_backup(installation, monkeypatch, changed):
    home, owner, args = installation
    probe.install(args, home, owner)
    path = home / changed if changed == "hooks.json" else owner / changed
    exclusive = probe.exclusive_snapshot

    def snapshot_then_edit(target, data):
        exclusive(target, data)
        if target.name == "observer-upgrade.json":
            path.write_bytes(path.read_bytes() + b"\n")

    monkeypatch.setattr(probe, "exclusive_snapshot", snapshot_then_edit)
    with pytest.raises(ValueError, match="changed"):
        probe.upgrade(home, owner)
    assert path.read_bytes().endswith(b"\n\n")


def test_rollback_refuses_user_changes_to_upgraded_observer(installation):
    home, owner, args = installation
    probe.install(args, home, owner)
    probe.upgrade(home, owner)
    (owner / "probe.py").write_bytes(b"new user edit")
    with pytest.raises(ValueError, match="changed"):
        probe.upgrade(home, owner, rollback=True)
    assert (owner / "probe.py").read_bytes() == b"new user edit"


@pytest.mark.parametrize(
    "arguments",
    [
        {"prompt": "gAAAAABciphertext==", "message": "Actual assignment"},
        {"description": "Actual assignment", "message": "A lower-priority assignment"},
        {"prompt": " ", "message": "Actual assignment"},
        {"message": {"encoded": "unknown representation"}},
    ],
)
def test_observer_candidate_matches_production_field_precedence(arguments):
    from ucode.smart_routing.routing import spawn_assignment

    assert probe.routing_assignment(arguments) == spawn_assignment(arguments)


def test_observer_does_not_route_a_different_field_when_first_is_encoded():
    from ucode.smart_routing.routing import spawn_assignment

    arguments = {"prompt": '"encoded first field"', "message": "Other field"}
    assert spawn_assignment(arguments) == arguments["prompt"]
    assert probe.routing_assignment(arguments) is None
