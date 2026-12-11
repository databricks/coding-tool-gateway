- date: 2026-12-02
- test: `tests/test_cowork_routing.py::test_stale_workspace_plugin_does_not_authenticate_or_send_assignment`
- kind: caught regression
- PR: #1957

All four cases failed without the runtime guard: a retained plugin could authenticate despite a changed Desktop workspace, workspace ID, selection or missing profile. The hook now reads the selected native profile before authentication and preserves normal delegation on mismatch. Configure coverage also retains real routing artifacts across failed MCP/skill refreshes.
