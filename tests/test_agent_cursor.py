"""Tests for the Cursor MCP-only agent integration."""

from __future__ import annotations

from ucode.agents import cursor

WS = "https://example.databricks.com"
# The proxy argv ucode registers for every MCP server (see build_mcp_proxy_argv).
PROXY_ARGV = ["ucode", "mcp-proxy", "--url", f"{WS}/api/2.0/mcp/functions/system/ai"]


class TestMcpServerEntry:
    def test_builds_stdio_command_entry_from_proxy_argv(self):
        entry = cursor.build_mcp_server_entry(PROXY_ARGV)
        # Cursor's stdio schema splits argv into command + args; no token here —
        # the proxy authenticates itself.
        assert entry == {"command": "ucode", "args": PROXY_ARGV[1:]}
        assert "headers" not in entry

    def test_http_entry_pins_cursor_cimd_client(self):
        assert cursor.build_http_mcp_server_entry("https://ws/mcp", "https://cursor.com/id") == {
            "url": "https://ws/mcp",
            "auth": {"CLIENT_ID": "https://cursor.com/id"},
        }
