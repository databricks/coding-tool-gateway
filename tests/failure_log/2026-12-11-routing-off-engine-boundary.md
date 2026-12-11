- date: 2026-12-11
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding`
- kind: caught regression
- PR: #2289

Claude 2.1.290 rejected the routing plugin because its off handler passed the engine object to an imported helper. Keep the handler and engine calls in `isaac-feedback.ts`, invoking the existing routing callback before confirming capture. Native plugin validation covers this boundary without model calls.
