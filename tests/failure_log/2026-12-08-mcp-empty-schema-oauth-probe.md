- date: 2026-12-08
- test: `tests/test_mcp.py::TestReconcileManagedMcpServers::test_empty_or_failed_schema_listing_does_not_probe_native_oauth`
- kind: caught regression
- PR: #2222

The empty and forbidden schema-listing cases issued OIDC metadata and invalid-code token requests before the list result was known. The reconciliation path now selects FULL metadata using static client eligibility and checks native OAuth only after a nonempty server list is resolved.
