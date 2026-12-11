- date: 2026-12-11
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[mod_tests/routing-logs.test.ts]`
- kind: caught regression
- PR: #2352

The native Claude renderer mapped one normalized explanation row to the first of two
distinct offered aliases. It now shows the historical inventory as unknown.
