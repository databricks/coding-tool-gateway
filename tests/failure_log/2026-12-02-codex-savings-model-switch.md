- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_idle_main_model_switch_preserves_running_child_baseline`
- kind: caught regression
- PR: #1989

Changing an idle main model invalidated an active child's captured baseline. Keep
that baseline and invalidate only in-flight work on the thread whose model changed.
