- date: 2026-12-04
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[savings.test.ts]`
- kind: test bug
- PR: pending

The new history test omitted the native completion event's isAborted field, so
it never reached the savings completion handler and asserted an earlier snapshot.
It now emits the full successful completion event. It uses the normal recorded
fixture and verifies distinct new requests beside retained legacy aggregate usage.
