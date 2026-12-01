- date: 2026-11-25
- test: Smart Router validation trace callback
- kind: caught regression
- PR: #1830

A synthetic trace exception converted a successful loopback validation into `CHECK_FAILED`. Diagnostic callbacks are now best-effort without changing the actual request or its result; the real-loopback regression preserves success and trace restoration.
