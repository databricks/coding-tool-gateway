- date: 2026-11-25
- test: `tests/test_metrics_delivery.py::test_short_command_delivers_final_metric_after_parent_exits[command-exit]`
- kind: pending investigation
- PR: #1830

Jobs 138955166922 and 138834350257 exited normally but received no metric within 5 s. Their logs do not distinguish contention loss from detached-exporter startup; the precondition fix in `2026-11-25-test-short-command-delivers-final-metric-after-parent-exits.md` awaits Windows validation, and test-only diagnostics capture future failures.
