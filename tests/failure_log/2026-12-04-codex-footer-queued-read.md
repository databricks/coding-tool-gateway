- date: 2026-12-04
- test: `tests/test_codex_metadata.py::test_footer_read_is_not_blocked_by_a_slow_turn`
- kind: caught regression
- PR: pending

Footer resource reads waited behind a slow turn in the interposer and exceeded Codex's one-second deadline. Forward the footer read independently of the turn queue.
