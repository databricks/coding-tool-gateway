- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_configure_switch_keeps_workspace_routing_preferences`
- kind: test bug
- PR: pending

All four workspace-switch cases failed when a previous CLI test left a mocked
state writer behind. Configure returned the right destination settings but could
not save them for status. Using one monkeypatch undo stack in the CLI fixture
restores the real writer before subsequent tests; switch and persistence assertions
are unchanged.
