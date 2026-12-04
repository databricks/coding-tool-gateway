- date: 2026-12-04
- test: `tests/test_token_fetch_recovery.py::test_token_oserror_matches_caller_recovery`
- kind: caught regression
- PR: #2076

An `OSError` from the real token-fetch path reached broad callers and was attributed to the
command. Deferred token metadata now preserves token-fetch attribution and each caller's outcome.
