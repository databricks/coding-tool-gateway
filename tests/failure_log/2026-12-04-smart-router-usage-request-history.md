- date: 2026-12-04
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[savings.test.ts]`
- kind: change detector
- PR: pending

Two session-reset cases compared the complete saved document with the old shape.
The requested per-request usage history adds an empty requests list and an explicit
history-completeness marker to fresh sessions. Their expected new-session document
now includes these fields; aggregate, baseline and reset expectations are retained.
