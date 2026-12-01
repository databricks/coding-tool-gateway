- date: 2026-12-01
- test: `test_native_routing_accepts_recovery_without_accepting_missing_route_evidence`
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Denied routed spawns and extra incomplete children invalidated otherwise successful file tasks. Separate explicit unsuccessful outcomes from completed receipts. Preserve strict assignment/candidate checks for all decisions and model/result checks for completed children; missing outcomes still fail. Only completed routed children can establish success or satisfy the display check.
