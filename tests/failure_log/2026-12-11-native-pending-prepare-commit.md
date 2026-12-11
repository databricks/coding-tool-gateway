- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts` pending and failed collector cases
- kind: caught regression
- PR: #2289

The native off handler waited for the preparation subprocess before dispatching confirmation. A stalled preparation could lose a successful transition on exit. Confirmation now dispatches independently with the same event identity and frozen routing controls; the tests assert it arrives while preparation is pending or failing.
