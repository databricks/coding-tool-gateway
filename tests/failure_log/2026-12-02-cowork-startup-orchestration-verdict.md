- date: 2026-12-02
- test: `tests/test_cowork_routing.py::test_auth_failure_and_missing_config_fail_open`
- kind: caught regression
- PR: #1957

Both authentication and verdict-write failure cases enabled orchestration without a successful validation result. Prompt and compaction context now require a positive cached verdict. The journey fails before the fix, passes after it and verifies that a later native routing request can validate successfully; no permanent startup-error verdict is introduced.
