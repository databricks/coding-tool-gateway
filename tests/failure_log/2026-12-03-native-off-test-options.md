- date: 2026-12-03
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[register.test.ts]`
- kind: test bug
- PR: #2065

The off-test rewrite removed the shared WITH_ISAAC options constant along with obsolete form fixtures. Restored the constant so the native tests load.
