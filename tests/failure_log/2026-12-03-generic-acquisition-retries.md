- date: 2026-12-03
- test: `tests/test_integration_runner.py::test_archive_http_retry_policy[503-vscode]`
- kind: test bug
- PR: https://github.com/databricks/unity-gateway/pull/2069

The existing runner retried only Antigravity transport failures; a transient VS Code
HTTP 503 failed setup immediately. The new regression fails against HEAD ef4b34be
with that HTTPError (offline injected response). Shared acquisition retries now cover
both archives and explicitly selected uv/npm installs, preserving permanent failures
and a single time budget. New real subprocess checks cover bounded retries, terminal
errors, logging/redaction, and no retry without acquisition opt-in. Caller coverage
checks both npm modes, checkout/release packages, and failure of pytest execution.
Streaming reads also detect premature Content-Length EOF before checksum validation.
No live downloads or inference were performed.
