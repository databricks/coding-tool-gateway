- date: 2026-12-01
- test: `tests/test_codex_metadata.py::test_savings_preserves_invalid_start_requests_for_native_errors`
- kind: caught regression
- PR: #1989

Opt-in savings indexed `thread/start` parameters before validating their type.
Missing, null or list parameters ended forwarding instead of letting native
Codex return its protocol error. The optional raw-event flag now requires an
object, leaving malformed requests intact.
