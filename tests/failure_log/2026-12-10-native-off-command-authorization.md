- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_off_requires_explicit_skill_command_in_current_turn`
- kind: change detector
- PR: unpublished

The test expected a form and then a single collection process. It now checks the authorized prepare/commit pair while preserving every rejection for unselected, quoted or unrelated commands.
