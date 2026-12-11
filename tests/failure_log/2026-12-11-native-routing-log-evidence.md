- date: 2026-12-11
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[mod_tests/routing-logs.test.ts]`
- kind: change detector
- PR: pending

The native fixture treated legacy offered models as known candidates. It now supplies
saved candidate evidence, partitions every raw alias pair exactly, and checks malformed
metadata falls back to the existing validated explanation rules.
