- date: 2026-12-02
- test: `tests/test_cowork_routing.py::test_managed_routing_defaults_and_explicit_workspace_controls`
- kind: caught regression
- PR: #1957

The journey failed because Cowork ignored Claude's saved managed Smart Routing setting and generated no routing plugin without a manual enable. Plugin generation, hook activation and status now share managed-default resolution, while explicit workspace preferences retain precedence. The same journey passes after the fix.
