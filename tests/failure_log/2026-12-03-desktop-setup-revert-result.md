- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_revert_failure_retains_workspace_state_and_allows_retry`
- kind: change detector
- PR: #2011

The test stub for MCP revert returned an empty dict after the real function began returning a named result with a separate cleanup-failure field. The CLI then raised `AttributeError` before the Desktop retry assertion. The stub now uses the new return shape.
