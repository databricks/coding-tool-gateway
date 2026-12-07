"""The entrypoint ug advertises for a Claude launch matches what Claude Code settles on."""

from __future__ import annotations

import os

import pytest

from ucode.agents import claude
from ucode.constants import UG_CLAUDE_ENTRYPOINT_ENV_VAR


@pytest.mark.parametrize(
    ("tool_args", "environ", "stdout_is_tty", "expected"),
    [
        ([], {}, True, "cli"),
        (["--model", "x"], {}, True, "cli"),
        (["-p", "hi"], {}, True, "sdk-cli"),
        (["--print", "hi"], {}, True, "sdk-cli"),
        ([], {}, False, "sdk-cli"),
        (["-p", "--", "-p"], {}, True, "sdk-cli"),
        (["--", "-p"], {}, True, "cli"),
        (["mcp", "serve"], {}, True, "mcp"),
        ([], {"CLAUDE_CODE_ACTION": "1"}, True, "claude-code-github-action"),
        ([], {"CLAUDE_CODE_ENTRYPOINT": "claude-vscode"}, True, "claude-vscode"),
        (["-p", "hi"], {"CLAUDE_CODE_ENTRYPOINT": "claude-vscode"}, True, "claude-vscode"),
        ([], {"CLAUDE_CODE_ENTRYPOINT": "sdk-py"}, True, "sdk-py"),
        (["-p", "hi"], {"CLAUDE_CODE_ENTRYPOINT": "cli"}, True, "sdk-cli"),
        ([], {"CLAUDE_CODE_ENTRYPOINT": "local_agent"}, True, "local-agent"),
        ([], {"CLAUDE_CODE_ENTRYPOINT": "not a token (x)"}, True, None),
    ],
)
def test_claude_entrypoint(tool_args, environ, stdout_is_tty, expected):
    assert claude.claude_entrypoint(tool_args, environ, stdout_is_tty=stdout_is_tty) == expected


def test_launch_publishes_entrypoint_for_the_header_mod(monkeypatch):
    """`launch` replaces any inherited value with this launch's, before anything can fail."""
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    monkeypatch.setenv(UG_CLAUDE_ENTRYPOINT_ENV_VAR, "stale")

    def stop(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(claude, "ensure_hooks_modules_gate", stop)
    with pytest.raises(KeyboardInterrupt):
        claude.launch({}, ["-p", "hi"], options=claude.LaunchOptions())

    assert os.environ[UG_CLAUDE_ENTRYPOINT_ENV_VAR] == "sdk-cli"
