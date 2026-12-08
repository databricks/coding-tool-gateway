- date: 2026-12-03
- test: `tests/test_mcp.py::TestReconcileManagedMcpServers::test_user_scope_tracks_shared_delivery_across_workspace_switches`
- kind: caught regression
- PR: #2011

Launch success was cached per workspace, but MCP registrations live in shared
user agent files. After A → B → A, A could skip reconciliation and keep B's
same-name proxy and B-only servers active. The last delivered fallback set is now
tracked across workspaces, so switching replaces the shared registrations even
when the service URL is unchanged but the proxy host differs.
If replacement fails, launch stops before the agent can use the previous
workspace's tools. The regression checks A → B → A and a switch to no managed
MCP servers while preserving a same-name project entry.
