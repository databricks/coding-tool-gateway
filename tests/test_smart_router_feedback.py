"""Codex off collection with a controlled Isaac subprocess boundary."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from ucode import cli
from ucode.smart_routing import feedback, route_validation, session_env, session_log
from ucode.smart_routing.codex_feedback import (
    TOOL_NAME,
    CodexSmartRouter,
)

runner = CliRunner()
SESSION_ID = "1cbd36a0-177f-4df1-a5c2-5495a86a04a7"
OFF_TURN_ID = "off-command-turn"
TASK_ID = "44160a3a-e643-4259-bc9d-3a40b1803704"
REASON = "  The routed model didn't finish my task.\nPlease check its tool use.  "


@pytest.fixture
def inline_feedback(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("CODEX_THREAD_ID", SESSION_ID)
    monkeypatch.setenv("ISAAC_SMART_ROUTER_FEEDBACK", "1")
    monkeypatch.setenv("ISAAC_LAUNCH_MODE", "direct")
    monkeypatch.delenv("SMART_ROUTER_CONFIG_VERSION", raising=False)
    monkeypatch.setenv("ENABLE_SMART_ROUTING_V2", "0")
    monkeypatch.setenv("ENABLE_SMART_ROUTING_SUBAGENT_ONLY", "1")
    controls = tmp_path / "session" / "env.json"
    controls.parent.mkdir()
    controls.write_text("{}")
    monkeypatch.setenv(session_env.SESSION_ENV_VAR, str(controls))
    monkeypatch.setattr(feedback.shutil, "which", lambda _: "/installed isaac")
    calls = []

    def isaac(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"session_id": SESSION_ID, "turn_id": TASK_ID}), ""
        )

    def upload(args, **kwargs):
        calls.append((args, {**kwargs, "input": kwargs["stdin"].read()}))
        return Mock(poll=Mock(return_value=0), wait=Mock(return_value=0))

    run = Mock(side_effect=isaac)
    popen = Mock(side_effect=upload)
    monkeypatch.setattr(feedback.subprocess_cross_os, "run", run)
    monkeypatch.setattr(feedback.subprocess_cross_os, "popen", popen)
    return controls, run, popen, calls


def off(reason=None, *, agent="codex", feedback_collected=False):
    args = [agent, "--disable-smart-routing"]
    if reason is not None:
        args.extend(["--smart-router-feedback", reason])
    if feedback_collected:
        args.append("--feedback-collected")
    return runner.invoke(cli.app, args)


@pytest.fixture
def native_router(inline_feedback):
    controls, *_ = inline_feedback
    router = CodexSmartRouter(controls)
    request = {"id": "start", "method": "thread/start", "params": {}}
    router.before_tui(request)
    assert request["params"]["dynamicTools"][0]["name"] == TOOL_NAME
    router.observe({"id": "start", "result": {"thread": {"id": SESSION_ID}}})
    register_off_command(router)
    return router


def register_off_command(router, turn_id=OFF_TURN_ID):
    router.before_tui(
        {
            "id": "off-command",
            "method": "turn/start",
            "params": {
                "threadId": SESSION_ID,
                "input": [
                    {"type": "text", "text": "$smart-router off"},
                    {
                        "type": "skill",
                        "name": "smart-router",
                        "path": "/skills/smart-router/SKILL.md",
                    },
                ],
            },
        }
    )
    router.observe({"id": "off-command", "result": {"turn": {"id": turn_id}}})


# A fixed id keeps collection identical across pytest-xdist workers.


def test_codex_skill_falls_back_to_exact_cli_toggles_without_the_native_tool():
    text = (Path(__file__).parents[1] / "skills/smart-router/SKILL.md").read_text()
    commands = [
        '"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex --enable-smart-routing',
        '"$UCODE_SMART_ROUTER_PYTHON" -m ucode.cli codex --disable-smart-routing',
    ]
    assert "ug_smart_router" in text
    for command in commands:
        assert f"`{command}`" in text
        assert f"Bash({command})" in text
    assert "-m ucode.cli codex --disable-smart-routing --" not in text
    assert "sandbox_permissions" not in text


def test_feedback_worker_stops_and_reaps_on_timeout():
    import asyncio

    process = Mock(poll=Mock(return_value=None))
    assert asyncio.run(feedback.wait_for_feedback(process, timeout=0.01)) is False
    process.kill.assert_called_once()
    process.wait.assert_called_once()


def test_closing_codex_leaves_detached_feedback_running():
    import asyncio

    process = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read(); print('finished')"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )

    async def run():
        task = asyncio.create_task(feedback.wait_for_feedback(process))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)

    try:
        asyncio.run(run())
        assert process.poll() is None, "Closing Codex killed feedback already sending"
        stdout, stderr = process.communicate("", timeout=3)
        assert process.returncode == 0, stderr
        assert stdout.strip() == "finished"
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=3)


UNSUPPORTED_CHECK = {
    "routing_disabled": True,
    "router_name": "stable",
    "routing_unsupported_reason": "insufficient_eligible_options",
    "eligible_route_options": [],
    "ineligible_route_options": [],
    "available_route_options": [{"model": "gpt-5", "harness": "codex"}],
    "validation_ms": 120,
}
FAILED_CHECK = {
    "routing_disabled": True,
    "router_name": "stable",
    "validation_failed": True,
    "validation_failure_reason": "Smart Router didn't respond in time",
    "eligible_route_options": [],
    "ineligible_route_options": [],
    "available_route_options": [],
    "validation_ms": 4000,
}
SUPPORTED_CHECK = {"routing_disabled": False}
CHECK_RAISES = RuntimeError("token unavailable")
UNEXPECTED_FAILURE_CHECK = {
    **FAILED_CHECK,
    "validation_failure_reason": route_validation.CHECK_FAILED_REASON,
}


@pytest.fixture
def session_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(session_log, "LOG_DIR", tmp_path / "sessions")
