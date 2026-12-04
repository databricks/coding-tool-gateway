- date: 2026-12-04
- test: `tests/test_token_fetch_recovery.py::test_recovered_token_memo_remains_terminal_when_required`
- kind: caught regression
- PR: #2076

Budget and skill-refresh callers continued after a memoized credential failure, but token
instrumentation recorded a terminal authentication error. Both parameterized cases failed
before the source fix. Existing handlers now record recovered failures while later required token acquisition
records a terminal command failure.

`test_indirect_token_failures_recover` also failed for router hooks, managed skill sync,
Cowork routing hooks, and Gemini background refresh. Their existing catch boundaries now record fallback outcomes.

Review follow-up: the managed Codex MCP composition handler caught token failures and continued
without a token error event. Regressions exercise both CLI memoized failure and SDK browser failure
through the real composition handler; a separate resolution failure stays outside token attribution.
A web-search tool token failure returns an error and is recorded as terminal. Cowork connector
warmup retains guidance without probing when its token fetch fails.
