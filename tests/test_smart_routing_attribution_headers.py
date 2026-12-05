"""Attribution headers that ucode sends on routes:select calls for Claude and Codex."""

from __future__ import annotations

import json

import pytest

from ucode import codex_config
from ucode.smart_routing import routing

WS = "https://example.com"
CLAUDE_MODELS = ["system.ai.claude-opus-4-8", "system.ai.claude-sonnet-5"]
CODEX_MODELS = ["system.ai.gpt-5-6-sol"]


@pytest.fixture
def codex_layers(tmp_path, monkeypatch):
    """Point Codex's managed, ucode and default config layers at temp files; return a writer."""
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    paths = {
        "managed": tmp_path / "managed_config.toml",
        "ucode": home / "ucode.config.toml",
        "default": home / "config.toml",
    }
    monkeypatch.setattr(codex_config, "codex_managed_config_path", lambda: paths["managed"])
    monkeypatch.setattr(codex_config, "DEFAULT_CODEX_CONFIG_PATH", paths["ucode"])

    def write(layer, http_headers=None, env_http_headers=None, provider="Databricks"):
        lines = []
        for table, headers in (
            ("http_headers", http_headers),
            ("env_http_headers", env_http_headers),
        ):
            if headers:
                lines.append(f"[model_providers.{provider}.{table}]")
                lines += [
                    f"{json.dumps(name)} = {json.dumps(value)}" for name, value in headers.items()
                ]
        paths[layer].write_text("\n".join(lines) + "\n", encoding="utf-8")

    return write


class TestAttributionHeaders:
    def test_claude_copies_harness_headers_and_ids(self):
        headers = routing.attribution_headers(
            "claude",
            session_id="sess-1",
            agent_id="agent-7",
            harness_headers={
                "x-databricks-use-coding-agent-mode": "true",
                "User-Agent": "ucode/1.0 claude/2.1 (linux; x86_64)",
                "Databricks-Custom-Coding-Agent": "claude-code",
            },
        )

        assert headers == {
            "x-databricks-use-coding-agent-mode": "true",
            "User-Agent": "ucode/1.0 claude/2.1 (linux; x86_64)",
            "Databricks-Custom-Coding-Agent": "claude-code",
            "x-claude-code-session-id": "sess-1",
            "x-claude-code-agent-id": "agent-7",
        }

    def test_payload_ids_replace_harness_headers_of_the_same_name(self):
        headers = routing.attribution_headers(
            "codex", session_id="cx-1", harness_headers={"Session-Id": "stale", "X-Bad": "a\nb"}
        )

        assert headers["session-id"] == "cx-1"
        assert "Session-Id" not in headers
        assert "X-Bad" not in headers

    def test_absent_values_are_omitted_not_sent_empty(self):
        headers = routing.attribution_headers("claude", session_id=None, agent_id="")

        assert set(headers) == {"User-Agent"}
        assert headers["User-Agent"].startswith("ucode/")

    def test_missing_harness_user_agent_falls_back_to_ucode(self):
        headers = routing.attribution_headers(
            "claude",
            session_id="sess-1",
            harness_headers={"Databricks-Custom-Client-Surfaces": "cli"},
        )

        assert headers["User-Agent"].startswith("ucode/")
        assert headers["Databricks-Custom-Client-Surfaces"] == "cli"

    def test_unsendable_id_is_omitted(self):
        headers = routing.attribution_headers("codex", session_id="bad\nvalue")

        assert "session-id" not in headers

    def test_codex_uses_generic_session_and_thread_names(self):
        headers = routing.attribution_headers("codex", session_id="cx-1", agent_id="th-2")

        assert headers["session-id"] == "cx-1"
        assert headers["thread-id"] == "th-2"
        assert "x-claude-code-session-id" not in headers
        assert headers["User-Agent"].startswith("ucode/")
