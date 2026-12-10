- date: 2026-12-10
- test: `tests/test_cli.py::TestWarmClaudeLaunchGatewayVerification::test_refresh_time_native_deny_keeps_final_permissions_without_discovery`
- kind: change detector
- PR: #2270

Removing mid-startup fallback recovery means the launch overlay no longer gains the
fallback writer's WebSearch deny. The native policy supplies that deny. The component
case retains the final search-mode assertion: the overlay must not hide the MCP after
catalog refresh adds a native deny. It also checks no search-model listing, saved fallback
model or MCP registration appears during that startup.
