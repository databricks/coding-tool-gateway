- date: 2026-12-01
- test: `tests/test_codex_smart_routing_v2.py::TestLaunchCodex::test_owns_app_server_interposer_and_tui_lifecycle`
- kind: change detector
- PR: #1978

The launch bearer stays out of the app-server environment and in an owner-only session file; the stable hook command derives that file from `UCODE_SESSION_ENV_FILE`.
