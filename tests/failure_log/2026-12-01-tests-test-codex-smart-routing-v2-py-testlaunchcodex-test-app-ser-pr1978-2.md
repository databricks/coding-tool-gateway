- date: 2026-12-01
- test: `tests/test_codex_smart_routing_v2.py::TestLaunchCodex::test_app_server_launch_runs_the_given_command_with_routing_settings`
- kind: change detector
- PR: #1978

The app-server launch keeps `OAUTH_TOKEN` out of its environment, and the routing hook derives the owner-only token file from session controls without a per-launch path in its command.
