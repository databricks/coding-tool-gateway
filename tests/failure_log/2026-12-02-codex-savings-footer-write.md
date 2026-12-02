- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_footer_write_failure_recovers_without_losing_valid_usage`
- kind: caught regression
- PR: #1989

A temporary footer write failure permanently discarded valid accounting. Hide the
unavailable display, retain accepted usage, and retry publication on idle refresh.
