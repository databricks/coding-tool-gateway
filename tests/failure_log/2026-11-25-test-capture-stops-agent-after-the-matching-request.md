- date: 2026-11-25
- test: `tests/test_e2e_user_agent.py::test_capture_stops_agent_after_the_matching_request`
- kind: test bug
- PR: #1830

Windows job 139150201102 exhausted the synthetic child's two-second request budget before `/wanted` arrived. Startup time was included and output was discarded, so the exact startup phase was not recorded. The child now signals readiness after imports before the unchanged two-second request clock starts; timeouts retain redacted child output.
