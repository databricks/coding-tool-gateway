- date: 2026-12-04
- test: `tests/test_token_fetch_recovery.py::test_cli_failure_recovers_then_auth_token_fails`
- kind: caught regression
- PR: #2076

After a recovered token failure, a later memoized terminal failure was attributed to `auth-token`.
Both observations now use token-fetch attribution while retaining true and false fallback values.
