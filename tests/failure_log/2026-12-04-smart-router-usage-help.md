- date: 2026-12-04
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[routing-logs.test.ts]`
- kind: change detector
- PR: pending

The native test pinned the complete old help string, so adding the requested usage
command failed its assertion. The help now includes usage; assertions check the
accepted command list. The same help assertions in register.test.ts were updated.
