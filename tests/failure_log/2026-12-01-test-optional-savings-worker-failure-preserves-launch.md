- date: 2026-12-01
- test: `test_optional_savings_worker_failure_preserves_launch`
- kind: caught regression
- PR: #850

Optional price-thread construction and start errors escaped launch. Both failures now preserve cached prices and report fallback telemetry.
