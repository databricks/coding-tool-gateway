- date: 2026-12-10
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding`
- kind: caught regression
- PR: #2267

The native compiler rejected a callback parameter carrying the engine interface. The shared cache now passes state to a top-level imported helper instead.
