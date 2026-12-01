- date: 2026-11-30
- test: `tests/test_codex_smart_routing_v2.py::test_runtime_is_disabled_when_managed_provider_overrides_the_relay`
- kind: caught regression
- PR: #1150

Managed provider settings take precedence over the launch relay; runtime now declines activation with a warning when they conflict.
