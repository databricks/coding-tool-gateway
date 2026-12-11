- date: 2026-12-11
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[register.test.ts]`
- kind: test bug
- PR: #2289

The generated shared-contract module placed a TypeScript assertion after a newline, which the native compiler rejected. Generate a plain constant from the JSON fixture so the native and Python contract checks use the same fields and stage values.
