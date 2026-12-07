- date: 2026-12-07
- test: `tests/test_metrics_isolation.py::test_failed_process_creation_is_isolated_and_worker_can_export_again`
- kind: change detector
- PR: pending

The expected observations omitted the new launch-origin attribute. The assertion now includes it.
