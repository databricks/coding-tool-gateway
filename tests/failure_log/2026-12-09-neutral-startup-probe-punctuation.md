- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_startup_probe_accepts_only_ready_with_optional_period_and_records_sanitized_response`
- kind: test bug
- PR: #2249

The neutral startup probe required the completed model reply to equal `READY` byte-for-byte. Native run 48411050861 showed a completed response rendered as `READY.`; the probe rejected it before submitting the measured routing-off task. The validator now accepts exactly `READY` or `READY.` after trimming surrounding whitespace. It still rejects other text and retains the completed-response, pinned-model, no-tools, and fresh-task-page checks. The attempt artifact records a bounded redacted response excerpt and normalized value with the generated prompt removed.
