- date: 2026-12-09
- test: `tests/test_gateway_proxy.py::TestEarlyStreamHeaders`, `tests/test_gateway_proxy_security.py::test_forwards_only_to_configured_workspace_with_query_and_refreshed_token`
- kind: test bug
- PR: not opened

The early-stream fixture supplied an unrelated Host header, which the shared local-client
validation now correctly rejects. Supply the actual listener authority while preserving
all timing and streaming assertions. Handler-level fixtures likewise provide local Host
and server context. The new mocked outbound response initially used an already-consumed
body; use a streaming ByteStream so the real response relay can consume it once.
