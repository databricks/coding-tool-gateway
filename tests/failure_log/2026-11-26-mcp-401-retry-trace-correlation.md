- date: 2026-11-26
- test: MCP 401 retry trace correlation
- kind: caught regression
- PR: #1830

Polly identified that the auth flow resubmits the same request after a connection login, causing the request hook to wrap its own trace a second time and record duplicate phases. The hook now recognizes its existing wrapper; a 401-to-200 regression checks one logical request ID and one phase record per attempt.
