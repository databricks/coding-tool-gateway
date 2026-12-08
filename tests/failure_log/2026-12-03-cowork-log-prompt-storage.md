- date: 2026-12-03
- test: `tests/test_smart_router_logs_cli.py::test_decision_hit_returns_full_record[cowork]`
- kind: caught regression
- PR: #1997

The cross-harness JSON detail check failed because Cowork alone stored the complete
assignment. Removed the Cowork exception: session history now stores the same
160-character preview, digest and length for Claude Code, Codex and Cowork. The
regression checks both the local file and JSON output for omitted assignment text.
