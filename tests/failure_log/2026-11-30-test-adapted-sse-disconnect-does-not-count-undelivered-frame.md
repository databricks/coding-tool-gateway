- date: 2026-11-30
- test: `tests/test_gateway_proxy.py::test_adapted_sse_disconnect_does_not_count_undelivered_frame`
- kind: caught regression
- PR: #1150

Adapted SSE metrics counted a frame before a disconnected client received it.
