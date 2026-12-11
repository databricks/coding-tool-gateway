- date: 2026-12-08
- test: `tests/test_mcp.py::TestReconcileManagedMcpServers::test_location_config_registers`
- kind: change detector
- PR: #2222

The schema resolver gained an optional request-local metadata argument, so this test's resolver stub rejected a new keyword before reaching its behavior assertions. The stub now accepts optional keywords while retaining the selector and registration assertions.
