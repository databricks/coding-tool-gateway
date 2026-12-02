- date: 2026-12-02
- test: `tests/test_mcp_proxy_shared.py::test_backend_crash_fails_session_and_next_agent_restarts`
- kind: test bug
- PR: #2009

Run 46924775243, job 143616354536 (Windows unit shard 16/64) failed with `assert 6852 != 6852`
after the first session had failed with `disconnected` and a replacement backend had answered the
next agent. Windows reused the killed backend's PID for the replacement. The test now compares the
endpoint secret, which every backend start mints anew.
