- date: 2026-12-04
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[savings.test.ts]`
- kind: caught regression
- PR: #2014

A main-thread side request after `turn.complete` reset the completed-turn state,
so later background steps did not save or refresh their estimate. Both existing
background timing cases reproduced stale token totals on `4e560d11`. Reset the
state only on the next prompt, and check the changed estimate after the child finishes.
