- date: 2026-12-03
- test: `tests/test_cli.py::TestDeniedMachineWorkspaceSwitch::test_incompatible_spec_restores_previous_selection_without_machine_policy[True]`
- kind: change detector
- PR: #2040

Best-effort managed-config reads now fetch their token through
`fetch_databricks_token_without_reauth` instead of `get_databricks_token`, so the test's
`get_databricks_token` stub no longer covered the read and the real untimed fetch
failed on this machine. The test now stubs both entry points; the spec-compatibility
behavior it checks is unchanged.
