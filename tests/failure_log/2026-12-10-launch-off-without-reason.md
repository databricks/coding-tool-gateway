- date: 2026-12-10
- test: `tests/test_smart_router.py::test_omni_launches_turn_routing_off_without_a_reason`
- kind: change detector
- PR: unpublished

The intended routing-off contract now permits every native launch mode without a reason. The test preserves its launch-mode and optional-reason cases and checks the saved routing controls.
