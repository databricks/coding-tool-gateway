- date: 2026-12-02
- test: `tests/test_copilot_app.py::test_status_waits_only_briefly_for_a_hung_app`
- kind: test bug
- PR: this PR

Floating-point rounding pushed the measured three-second budget just above the limit on Windows; the test now uses a fixed clock for the deadline calculation.
