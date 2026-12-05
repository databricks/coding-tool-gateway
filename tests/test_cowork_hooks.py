"""Cowork connector hooks: token warm-up, upstream probes, idle detection, and guidance."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from ucode.agents.desktop import cowork_hooks

SERVERS = {
    "github": "https://workspace.example/api/2.0/mcp/github",
    "jira": "https://workspace.example/api/2.0/mcp/jira",
}
NOW = datetime(2026, 10, 28, 14, 2, tzinfo=UTC)


class SignInError(Exception):
    error = SimpleNamespace(code=-32006)


@pytest.fixture
def probes(monkeypatch):
    calls = []
    failing = set()
    signed_out = set()

    async def probe(url, token, timeout):
        calls.append((url, token))
        if url in failing:
            raise RuntimeError("not ready")
        if url in signed_out:
            raise ExceptionGroup("probe", [SignInError()])

    monkeypatch.setattr(cowork_hooks, "get_databricks_token", lambda *args: "tok")
    monkeypatch.setattr(cowork_hooks, "_probe", probe)
    return calls, failing, signed_out


def _context(output, event):
    assert output["hookSpecificOutput"]["hookEventName"] == event
    return output["hookSpecificOutput"]["additionalContext"]


def _transcript(tmp_path, *entries):
    path = tmp_path / "session.jsonl"
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    return str(path)


def _prompt(transcript_path):
    return cowork_hooks.hook_output(
        {
            "hook_event_name": "UserPromptSubmit",
            "prompt": "search online sources",
            "transcript_path": transcript_path,
        },
        SERVERS,
        "https://workspace.example",
        "chosen",
        now=NOW,
    )


@pytest.mark.parametrize(
    "error",
    [
        SignInError(),
        SimpleNamespace(error=SimpleNamespace(code=-32042)),
        SimpleNamespace(response=SimpleNamespace(status_code=401)),
        ExceptionGroup("outer", [ExceptionGroup("inner", [SignInError()])]),
    ],
)
def test_sign_in_errors_are_recognized(error):
    assert cowork_hooks._is_sign_in_error(error)


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("boom"),
        SimpleNamespace(error=SimpleNamespace(code=-32603)),
        SimpleNamespace(response=SimpleNamespace(status_code=403)),
    ],
)
def test_other_errors_are_not_sign_in(error):
    assert not cowork_hooks._is_sign_in_error(error)
