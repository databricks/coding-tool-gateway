- date: 2026-12-11
- test: `tests/test_claude_smart_routing_v2.py::test_backend_candidate_partition_reaches_saved_claude_logs_and_detail`
- kind: change detector
- PR: pending

Detail output decodes `system.ai.` model IDs to their user-facing short names. The
assertions now use those displayed names while still checking selected and ineligible
candidate classification.
