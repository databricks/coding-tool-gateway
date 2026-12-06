- date: 2026-12-06
- test: `tests/test_claude_gateway_catalog_reuse.py::test_launch_reuses_complete_catalog`
- kind: test bug
- PR: pending

The loopback assertion treated HTTP header names as case-sensitive. The test now compares names case-insensitively, as HTTP requires.
