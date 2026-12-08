- date: 2026-12-08
- test: `tests/native_claude/test_mod.py::test_savings_tracking_obeys_cli_session_controls`
- kind: change detector
- PR: #2216

The in-session toggle now writes only the listed routing vars (off writes the three
`ROUTING_TOGGLE_ENV_KEYS` zeros; on writes the resolved launch preset), not the former
whole-`SMART_ROUTING_ENV_KEYS` clear and empty enable. The test still asserted the old
file shapes (`ENABLE_SMART_ROUTING_SAVINGS == "0"` on off, `{}` on on) and KeyErrored.
The assertions now follow `routing_toggle_values`; the recorded-usage totals the test
guards are unchanged, because the mod gates savings recording on routing being on.
