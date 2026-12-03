- date: 2026-12-03
- test: `tests/test_desktop_scope.py::test_plain_revert_cleans_available_scopes_and_retries_mdm`
- kind: change detector
- PR: #2011

The Desktop scope test mocked MCP revert with an empty dict after its return type changed. CI raised `AttributeError` before testing Desktop cleanup. The stub now returns the named revert result.
