- date: 2026-12-10
- test: `tests/integration/test_ug_smart_routing_hooks.py::_toggle_with_skill`
- kind: change detector
- PR: #2267

The shared toggle helper expected only the original Codex skills and rejected the
new ug-smart-router alias before invoking any toggle. Its expected inventory now
includes the Codex alias. Routing controls, completed tool results, and child
routing assertions remain unchanged.
