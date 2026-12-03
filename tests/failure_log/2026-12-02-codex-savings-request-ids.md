- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_server_request_cannot_consume_pending_session_start`, `tests/test_codex_metadata.py::test_native_usage_opt_in_and_forwarding_survive_stalled_accounting`
- kind: caught regression
- PR: #1989

An app-server approval request could share an ID with a pending client `thread/start`.
The savings interposer consumed the pending native raw-event subscription, and the
accounting adapter could consume the pending session identity. Only response messages
may complete client requests.

`test_native_usage_opt_in_and_forwarding_survive_stalled_accounting` now forwards a
colliding server request before the startup response and checks the native subscription.
`test_server_request_cannot_consume_pending_session_start` checks that the session still
produces its own savings estimate. Both failed before the response-only guards.
