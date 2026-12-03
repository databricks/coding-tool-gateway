- date: 2026-12-02
- test: `tests/integration/test_ug_configure_claude_desktop.py::test_ug_configure_claude_desktop_profile_lifecycle`
- kind: test bug
- PR: #1958

The lifecycle journey required every configured ID to be aliased while also requiring a readable Claude ID. Removed the contradictory assertion; the complete expected catalog inventory, credential, inference, MCP, preservation and revert checks remain.
