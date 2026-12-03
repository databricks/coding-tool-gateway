- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_configure_switch_keeps_workspace_routing_preferences`
- kind: test bug
- PR: #2061

All four workspace-switch cases failed when a previous CLI test left a mocked
state writer behind. Configure returned the right destination settings but could
not save them for status. The shared undo-stack fix landed in #2003. This PR commits
a serial CLI-to-Cowork regression to prevent the leak returning; switch and
persistence assertions are unchanged.
