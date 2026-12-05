"""Behavioral coverage for session-local Smart Router controls."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ucode import cli, skills
from ucode.smart_routing import session_env, v2

runner = CliRunner()


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_orchestrator_hook_activates_in_fresh_process(tmp_path, agent):
    controls = tmp_path / "controls.json"
    controls.write_text("{}")
    result = subprocess.run(
        [sys.executable, "-m", "ucode.smart_routing.orchestrator", "--agent", agent],
        input=json.dumps({"hook_event_name": "UserPromptSubmit"}),
        env={
            **os.environ,
            "SMART_ROUTER_CONFIG_VERSION": "subagent_orch_v0",
            session_env.SESSION_ENV_VAR: str(controls),
        },
        capture_output=True,
        text=True,
        timeout=20,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "UserPromptSubmit"
    assert "Smart Router Orchestrator is on for this session." in output["additionalContext"]


@pytest.fixture(autouse=True)
def _checkout_skill_bundle(monkeypatch):
    # An editable Python install can still contain an older wheel's copied skill resources.
    monkeypatch.setattr(skills, "_skills_source", lambda: Path(__file__).parents[1] / "skills")
    monkeypatch.setattr(session_env, "CONTROLS_READ_RETRY_SECONDS", 0)


@pytest.mark.parametrize(
    "launch_mode,reason,turned_off",
    [
        ("omni", None, True),
        (None, None, False),
        ("direct", "too short", False),
        (None, "the router picked a weak model", True),
    ],
)
def test_omni_launches_turn_routing_off_without_a_reason(tmp_path, launch_mode, reason, turned_off):
    session_file = tmp_path / "env.json"
    session_file.write_text("{}")
    env = {
        session_env.SESSION_ENV_VAR: str(session_file),
        "ISAAC_SMART_ROUTER_FEEDBACK": "1",
        "ISAAC_LAUNCH_MODE": launch_mode,
    }
    args = ["claude", "--disable-smart-routing"]
    if reason is not None:
        args += ["--smart-router-feedback", reason]

    result = runner.invoke(cli.app, args, env=env)

    assert result.exit_code == (0 if turned_off else 2), result.output
    saved = json.loads(session_file.read_text())
    assert saved == (dict.fromkeys(v2.SMART_ROUTING_ENV_KEYS, "0") if turned_off else {})


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_session_controls_reply_with_the_session_state(tmp_path, agent):
    session_file = tmp_path / "env.json"
    session_file.write_text("{}")
    env = {session_env.SESSION_ENV_VAR: str(session_file)}
    replies = []

    for flag in (
        "--disable-smart-routing",
        "--disable-smart-routing",
        "--enable-smart-routing",
        "--enable-smart-routing",
    ):
        result = runner.invoke(cli.app, [agent, flag], env=env)
        assert result.exit_code == 0, result.output
        replies.append(" ".join(result.output.split()))

    assert replies == [
        "✔ Smart Router is off for this session",
        "✔ Smart Router is already off for this session",
        "✔ Smart Router is on for this session",
        "✔ Smart Router is already on for this session",
    ]
