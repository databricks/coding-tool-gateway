- date: 2026-12-01
- test: `tests/test_codex_statusline.py::test_warning_and_savings_use_the_same_validation_snapshot`
- kind: caught regression
- PR: #1989

The footer read validation separately for routing status and savings. Clearing
a warning between those reads displayed both the warning and a savings estimate.
Both segments now use the same validation decision, preserving warning priority.
