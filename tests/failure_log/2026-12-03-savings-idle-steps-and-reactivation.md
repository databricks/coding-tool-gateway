- date: 2026-12-03
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[savings.test.ts]`
- kind: caught regression
- PR: #2014

Native fixtures on Claude 2.1.325 reproduced unsaved successive background steps,
unsaved work beginning after the parent completed, and a quick OFF/ON retaining
the old compact display. Keep the completed-turn state until the next main turn
and require a new introduction and reader receipt on re-enable. The existing OFF
recovery fixture now submits a prompt after the renewed introduction.
