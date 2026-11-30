- date: 2026-11-30
- test: `tests/integration/test_ug_codex_routing_metadata.py` toggle journeys
- kind: change detector
- PR: #1954

Run 46485344775: jobs 142083784680, 142083921195 and 142083921070 passed child continuity and toggle receipts, then expected model-request metadata for local commands. Launcher toggles now perform no inference. Expectations cover real task turns only; the empty-tree journey adds a completed task while off before re-enabling routing, preserving both state checks and uninterrupted history.
