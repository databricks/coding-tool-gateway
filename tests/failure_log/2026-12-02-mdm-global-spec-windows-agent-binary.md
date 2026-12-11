- date: 2026-12-02
- test: `tests/test_cli.py::TestDeniedMachineWorkspaceSwitch::test_global_configure_exits_nonzero_on_incompatible_spec`
- kind: test bug
- PR: #2010

Windows CI did not have the Claude binary, so configure attempted installation and exited before the test reached its incompatible-spec assertion. The test now stubs prerequisite binary installation; it still exercises the public configure command, policy read, exit status, upgrade message, and lack of agent configuration writes.
