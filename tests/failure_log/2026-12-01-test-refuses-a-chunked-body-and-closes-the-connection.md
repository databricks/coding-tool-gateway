- date: 2026-12-01
- test: `tests/test_copilot_relay.py::TestGate::test_refuses_a_chunked_body_and_closes_the_connection`
- kind: caught regression
- PR: #1972

Windows job 142201702150 received WinError 10053 after the relay replied to unsupported transfer encoding and closed with unread request bytes. The relay now sends its rejection, half-closes, and drains incoming data within a fixed time and size bound.
