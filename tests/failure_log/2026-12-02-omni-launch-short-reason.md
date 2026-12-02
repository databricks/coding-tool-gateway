- date: 2026-12-02
- test: `tests/test_smart_router.py::test_omni_launches_turn_routing_off_without_a_reason`
- kind: change detector
- PR: #1995

The direct-launch case still expected a short reason to fail after the minimum
length was removed. It now expects the routing controls to turn off for a short
reason and remain unchanged for whitespace. Omni's reason-free path is unchanged.
