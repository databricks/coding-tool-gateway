- date: 2026-12-11
- test: `tests/test_codex_metadata.py::test_overlapping_pending_deliveries_keep_each_process_during_backpressure`
- kind: change detector
- PR: #2289

The old test replaced the router with an impossible explicit-off upload response.
Use real manual model selections separated by re-enabling routing. Hold their
native delivery notices pending and require both distinct reports to complete,
without losing an upload or starting another model or shell request.
