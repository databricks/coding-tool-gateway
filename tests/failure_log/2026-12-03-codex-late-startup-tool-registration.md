- date: 2026-12-03
- test: `tests/test_codex_metadata.py::test_late_verdict_before_any_settings_update_resyncs_from_thread_start`
- kind: change detector
- PR: #1954

Rebasing onto main added three startup-verdict cases whose shared helper expected a
registered toggle tool. Require its absence for launcher-owned commands; retain the
model, sandbox, collaboration-mode, and missing-settings diagnostics assertions.
