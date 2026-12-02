- date: 2026-12-02
- test: `tests/test_agent_codex.py::TestCodexManagedConfig::test_desktop_workspace_auth_fallback_keeps_its_catalog`
- kind: caught regression
- PR: #1985

Desktop configured for workspace A with an older runtime read the shared CLI catalog. Discovery on workspace B replaced its contents. Desktop now keeps its own catalog for either authentication mode.
