- date: 2026-12-11
- test: `tests/test_metrics.py::test_privileged_command_marks_possible_password_wait`
- kind: caught regression
- PR: pending

Passwordless sudo with a terminal was marked as an interactive wait. Check the cached sudo password probe before marking the wait.
