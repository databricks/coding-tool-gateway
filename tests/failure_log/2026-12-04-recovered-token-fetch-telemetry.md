- date: 2026-12-04
- test: `tests/test_token_fetch_recovery.py::test_recovered_token_memo_remains_terminal_when_required`
- kind: caught regression
- PR: #2076

Budget and skill-refresh callers continued after a memoized credential failure, but token
instrumentation recorded a terminal authentication error. Both parameterized cases failed
before the source fix. Recovery scopes now classify matching caught token exceptions as
fallbacks while later required token acquisition still records a terminal failure.

`test_indirect_token_failures_recover` also failed for router hooks, managed skill sync,
Cowork routing hooks, and Gemini background refresh. Their indirect token acquisitions now
inherit matching operation-scoped recovery classification from the existing catch boundary.
