- date: 2026-11-21
- test: `tests/test_tui_request_recorder.py::test_claude_protocol_projects_only_safe_response_metadata`
- kind: test bug
- PR: #1823

gzip bytes embedded the current time in the test id; now `mtime=0`
