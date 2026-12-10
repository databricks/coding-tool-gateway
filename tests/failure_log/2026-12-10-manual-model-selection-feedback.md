- date: 2026-12-10
- test: `tests/test_codex_metadata.py::test_auto_manual_selection_feedback_preserves_effort_and_monitors_delivery`
- kind: caught regression
- PR: #2289

Codex's manual model picker shares the routing-control implementation. Removing the off form also removed its required reason and delivery handling. An explicit manual-model-selection path restores that behavior while slash-command off uses automatic capture.
