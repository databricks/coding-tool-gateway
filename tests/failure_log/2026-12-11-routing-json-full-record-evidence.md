- date: 2026-12-11
- test: `tests/test_smart_router_logs_cli.py::test_decision_hit_returns_full_record`
- kind: change detector
- PR: pending

The fixture relied on offered models being treated as candidates. It now provides
validated candidate evidence and checks both classified candidates and the separately
saved offered inventory.
