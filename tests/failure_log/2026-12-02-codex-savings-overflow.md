- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_queue_overflow_does_not_poison_a_fresh_session`
- kind: caught regression
- PR: #1989

Queue overflow disabled every later session on the connection. Invalidate sessions
that may have lost events, then allow a fresh session to collect complete usage.
