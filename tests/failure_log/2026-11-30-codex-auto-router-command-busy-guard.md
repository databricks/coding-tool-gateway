- date: 2026-11-30
- test: `tests/test_codex_metadata.py::test_auto_manual_selection_blocks_router_commands_and_preserves_feedback`
- kind: caught regression
- PR: #1954

Delayed Auto feedback preparation reproduced native router commands bypassing the busy guard. Run Auto's existing guard first; both cancel and valid-reason completion remain covered, with no second preparation or submission.
