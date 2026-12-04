- date: 2026-12-04
- test: `tests/test_token_fetch_recovery.py::test_auth_token_command_reports_terminal_failure`
- kind: caught regression
- PR: #2076

A memoized terminal token failure from `auth-token` was attributed to the CLI command. The
token-fetch measurement now supplies the operation while preserving the terminal outcome.
