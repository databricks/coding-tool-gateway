- date: 2026-12-03
- test: `tests/test_mcp.py::TestReconcileManagedMcpServers::test_user_fallback_moves_to_managed_file_only_for_matching_url`
- kind: caught regression
- PR: #2011

When a first launch found an MCP server already delivered by MDM, cleanup used
the general Claude removal path, which removes matching names from project and
local scope as well as user scope. Managed fallback cleanup now writes only the
user MCP config. The malformed user-config CLI fallback removes only user scope.
