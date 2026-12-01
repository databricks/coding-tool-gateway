- date: 2026-11-25
- test: `tests/test_metrics_delivery.py::test_short_command_delivers_final_metric_after_parent_exits[command-exit]`
- kind: test bug
- PR: #1830

The test could race the export worker's lock and lose the deliberately nonblocking bind; it now waits for the pipe reader and idle worker before issuing the command, without changing existing deadlines or the contention-drop contract. Fifty Linux xdist repetitions passed; the Windows failure mechanism remains unconfirmed.
