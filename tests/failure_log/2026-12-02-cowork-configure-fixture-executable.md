- date: 2026-12-02
- test: `tests/test_desktop_configure_cli.py::test_single_managed_claude_configures_cowork`
- kind: test bug
- PR: #1957

Linux and Windows CI failed because the component fixture supplied an MCP server without controlling external executable discovery. Plugin generation rejected the unresolved bare `ug` command; the later config-file assertion failed. The fixture now supplies the absolute test interpreter at that boundary, keeping profile, MCP argv and plugin generation real. The same test reproduces the failure before the fix and passes afterward with `ug` absent from PATH.
