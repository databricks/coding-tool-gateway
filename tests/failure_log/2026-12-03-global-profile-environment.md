- date: 2026-12-03
- test: `tests/test_published_agent_config.py::TestGlobalCli::test_published_config_rebuilds_and_provisions_desktop`
- kind: caught regression
- PR: #2002

With `UG_WORKSPACE` set to another host, global configure rejected an explicit profile
instead of using its workspace. The added profile-only case failed before the fix.
Global configure now gives explicit flags precedence over the environment, as other scopes do.
