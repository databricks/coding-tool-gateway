- date: 2026-12-04
- test: `tests/test_custom_oauth.py::TestCustomClientToken::test_native_mcp_token_failure_records_recovery`
- kind: caught regression
- PR: #2076

Managed Codex MCP configuration recovered from SDK browser-login failure but attributed the
event to token fetch. The innermost login operation is now retained with fallback enabled.
