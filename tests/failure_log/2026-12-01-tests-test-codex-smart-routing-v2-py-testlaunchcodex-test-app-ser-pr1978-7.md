- date: 2026-12-01
- test: `tests/test_codex_smart_routing_v2.py::TestLaunchCodex::test_app_server_launch_cleans_token_file_when_setup_raises`
- kind: caught regression
- PR: #1978

The launch token file was only deleted by the TUI cleanup path; app-server setup failures now clean it up too.
