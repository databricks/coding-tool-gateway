- date: 2026-12-10
- test: `tests/native_claude/test_mod.py::test_smart_router_namespaced_command_toggles_without_inference`, `tests/test_cowork_routing.py::test_orchestrator_context_names_cowork_roles_and_follows_live_state`
- kind: caught regression
- PR: #2267

A launch plugin named ug shadows the configured Code connector plugin. Copy its
existing connector skill into the shared bundle only for the matching enabled
registration and config root; reject linked resources. The native regression
configures the real companion, checks both discovered commands and zero-turn
routing toggles. Unit cases retain disabled/foreign-root/foreign-source guards.

The Cowork component fixture also read skills from another installed UG version.
Select this checkout's real bundled templates in the fixture; keep its namespace
and live-state assertions.
