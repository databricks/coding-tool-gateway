- date: 2026-12-02
- test: `tests/test_cowork_routing.py::test_configure_switch_keeps_workspace_routing_preferences`
- kind: caught regression
- PR: #1957

All four cases failed before the fix: configure carried the source workspace's Cowork override into the destination, suppressing a managed default or overwriting explicit off. Include the routing preference among fields restored from the destination during workspace switches. The real state-persistence round trips now pass for separate hosts and distinct workspace IDs on one host.
