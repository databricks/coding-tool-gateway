"""Unit checks for the integration harness's virtual terminal screen."""

import json
import sys
import time
from contextlib import nullcontext
from pathlib import Path

import pyte
import pytest

from tests.integration.utils.harness import UserSession
from tests.integration.utils.terminal import AgentTerminal, TerminalProcess, TerminalScreen


@pytest.mark.parametrize("fail", [False, True])
def test_terminal_preserves_redacted_proxy_diagnostics_outside_screen(tmp_path, fail):
    root, project = tmp_path / "session", tmp_path / "project"
    root.mkdir()
    project.mkdir()
    session = UserSession(root, project, Path(sys.executable), tmp_path / "artifacts")
    session.env["DATABRICKS_BEARER"] = "test-secret-bearer"
    command = [
        str(session.binary),
        "-c",
        "import os, sys; "
        "from ucode.gateway_proxy import log_proxy_diagnostic; "
        "print('prompt-ready', flush=True); input(); "
        "log_proxy_diagnostic('request_start', request_id=os.environ['DATABRICKS_BEARER']); "
        "print('ordinary stderr remains visible', file=sys.stderr, flush=True); "
        "print('diagnostic-recorded', flush=True); input()",
    ]
    expected = (
        pytest.raises(RuntimeError, match="simulated test failure") if fail else nullcontext()
    )
    with expected:
        with TerminalProcess(session, "ug", command, "diagnostic-terminal") as terminal:
            terminal.wait_for(lambda screen: "prompt-ready" in screen, "initial prompt")
            terminal.send("\r", "emit proxy diagnostic")
            terminal.wait_for(lambda screen: "diagnostic-recorded" in screen, "diagnostic emitted")
            assert "ordinary stderr remains visible" in terminal.visible
            assert "[ucode-relay]" not in terminal.visible
            if fail:
                raise RuntimeError("simulated test failure")

    recorded = json.loads((session.artifacts / "diagnostic-terminal.json").read_text())
    assert "[ucode-relay]" not in recorded["transcript"]
    assert "test-secret-bearer" not in json.dumps(recorded)
    event = json.loads(recorded["proxy_diagnostics"].strip().removeprefix("[ucode-relay] "))
    assert isinstance(event.pop("timestamp_ms"), int)
    assert event == {"event": "request_start", "request_id": "<redacted>"}


def test_terminal_preserves_redacted_mcp_transport_diagnostics_on_failure(tmp_path):
    root, project = tmp_path / "session", tmp_path / "project"
    root.mkdir()
    project.mkdir()
    session = UserSession(root, project, Path(sys.executable), tmp_path / "artifacts")
    session.env["DATABRICKS_BEARER"] = 'synthetic-"secret'
    log_dir = session.home / ".ucode/mcp-proxy/component"
    log_dir.mkdir(parents=True)
    event = {
        "timestamp_ms": 123,
        "session_id": "session-one",
        "event": "transport",
        "phase": "connection.connect_tcp.failed",
        "error_type": "ConnectTimeout",
        "request_id": 'synthetic-"secret',
        "private_data": "private-prompt",
    }
    dropped = {
        "timestamp_ms": 124,
        "session_id": "backend",
        "event": "diagnostic_dropped",
        "dropped_count": 3,
    }
    (log_dir / "backend.log").write_text(
        "private backend message\n"
        + "mcp-diagnostic "
        + json.dumps(event)
        + "\n"
        + "mcp-diagnostic "
        + json.dumps(dropped)
        + "\n"
    )
    (log_dir / "transport.log").write_text("mcp-diagnostic " + json.dumps(event) + "\n")
    (log_dir / "transport.log.1").write_text("mcp-diagnostic " + json.dumps(dropped) + "\n")
    (log_dir / "transport.log.2").write_text("mcp-diagnostic " + json.dumps(dropped) + "\n")
    command = [str(session.binary), "-c", "print('ready', flush=True); input()"]
    with pytest.raises(RuntimeError, match="simulated failure"):
        with TerminalProcess(session, "ug", command, "mcp-diagnostics") as terminal:
            terminal.wait_for(lambda screen: "ready" in screen, "prompt")
            raise RuntimeError("simulated failure")
    recorded = json.loads((session.artifacts / "mcp-diagnostics.json").read_text())
    expected = {key: value for key, value in event.items() if key != "private_data"}
    expected["request_id"] = "<redacted>"
    assert recorded["mcp_transport_diagnostics"] == [
        {"backend": "component", "file": "backend.log", "events": [expected, dropped]},
        {"backend": "component", "file": "transport.log", "events": [expected]},
        {"backend": "component", "file": "transport.log.1", "events": [dropped]},
    ]
    assert 'synthetic-\\"secret' not in json.dumps(recorded)
    assert "private backend message" not in json.dumps(recorded)
    assert "private-prompt" not in json.dumps(recorded)


def test_terminal_preserves_redacted_router_validation_on_failure(tmp_path):
    root, project = tmp_path / "session", tmp_path / "project"
    root.mkdir()
    project.mkdir()
    session = UserSession(root, project, Path(sys.executable), tmp_path / "artifacts")
    session.env["DATABRICKS_BEARER"] = "synthetic-secret"
    log_dir = session.home / ".ucode/smart-router/sessions"
    log_dir.mkdir(parents=True)
    record = {
        "type": "route_validation",
        "validation_failed": True,
        "validation_failure_reason": "Smart Router didn't respond in time",
        "validation_diagnostics": "connect_dns_tcp=1ms, ttfb=4000ms+, request_id=synthetic-secret",
        "validation_ms": 4003,
    }
    other = {"type": "decision", "prompt": "private-prompt"}
    (log_dir / "codex-test.jsonl").write_text(json.dumps(record) + "\n" + json.dumps(other) + "\n")
    (log_dir / "broken.jsonl").write_text("{invalid}\n")
    command = [str(session.binary), "-c", "print('ready', flush=True); input()"]
    with pytest.raises(RuntimeError, match="simulated failure"):
        with TerminalProcess(session, "ug", command, "router-diagnostics") as terminal:
            terminal.wait_for(lambda screen: "ready" in screen, "prompt")
            raise RuntimeError("simulated failure")
    recorded = json.loads((session.artifacts / "router-diagnostics.json").read_text())
    assert recorded["route_validations"] == [
        {"read_error": "JSONDecodeError"},
        {
            "validation_failed": True,
            "validation_failure_reason": "Smart Router didn't respond in time",
            "validation_diagnostics": "connect_dns_tcp=1ms, ttfb=4000ms+, request_id=<redacted>",
            "validation_ms": 4003,
        },
    ]
    assert "private-prompt" not in json.dumps(recorded)
    assert "synthetic-secret" not in json.dumps(recorded)


def _screen() -> TerminalScreen:
    return TerminalScreen(10, 2, lambda data: None)


def test_display_renders_text_like_pyte():
    screen = _screen()
    pyte.Stream(screen).feed("hi 世界")

    assert screen.display[0] == "hi 世界" + " " * 3
    assert screen.display == pyte.Screen.display.fget(screen)


def test_display_treats_an_empty_cell_as_a_space():
    screen = _screen()
    pyte.Stream(screen).feed("ab")
    screen.buffer[0][1] = screen.buffer[0][1]._replace(data="")

    assert screen.display[0] == "a" + " " * 9


class _TaskWaitTerminal:
    wait_for_task = AgentTerminal.wait_for_task

    def __init__(self, session, screens):
        self.agent = "claude"
        self.session = session
        self.screens = screens
        self.sent = []

    def approve_windows_command(self, screen):
        return False

    def send(self, keys, reason):
        self.sent.append((keys, reason))

    def wait_for(self, predicate, description, timeout):
        assert not any(predicate(screen) for screen in self.screens[:-1])
        assert predicate(self.screens[-1]), description


class _Task:
    filename = "input.txt"

    def __init__(self):
        self.asserted = False

    def completed(self, session, agent):
        return True

    def assert_completed(self, session, agent):
        self.asserted = True


def test_wait_for_task_custom_evidence_keeps_permission_handling(tmp_path):
    session = type("Session", (), {"cwd": tmp_path / "project"})()
    dialog = f'Do you want to proceed?\nfind {tmp_path} -name "input.txt" 2>/dev/null\n❯ 1. Yes'
    terminal = _TaskWaitTerminal(session, [dialog, "ready"])
    task = _Task()
    terminal.wait_for_task(task, completion=lambda: True)
    assert terminal.sent == [("\r", "allow read-only search for input.txt")]
    assert not task.asserted


def test_wait_for_task_default_still_asserts_parent_answer():
    terminal = _TaskWaitTerminal(None, ["ready"])
    task = _Task()
    terminal.wait_for_task(task)
    assert task.asserted


def test_wait_for_task_custom_evidence_does_not_hide_api_errors():
    terminal = _TaskWaitTerminal(None, ["unexpected status 401"])
    with pytest.raises(AssertionError, match="terminal API error"):
        terminal.wait_for_task(_Task(), completion=lambda: True)


class _Clock:
    # wait_for treats a 0.0 stability start as unset, so the clock never reads zero.
    start = 1000.0

    def __init__(self):
        self.now = self.start

    @property
    def elapsed(self):
        return self.now - self.start

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    return clock


_MCP_SERVICES = {
    "ug_e2e.tools.fixture_metadata": "describe_fixture",
    "ug_e2e.tools.fixture_reader": "read_fixture",
}
_MCP_BUDGET = 120
