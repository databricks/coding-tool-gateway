- date: 2026-12-11
- test: `tests/test_claude_mod.py::test_plugin_contains_mod_entry_point`
- kind: caught regression
- PR: #2289

The routing-effort flag added on main was missing from the native feedback registry, so valid saved controls could not be frozen. Include it in the existing binary validation. The registry coverage test failed before this fix; its assertions are unchanged.
