- date: 2026-12-05
- test: `tests/test_macos_cowork_harness.py::test_session_command_timing_is_correlated_without_recording_arguments`
- kind: change detector
- PR: #2141

The PR identifies the investigated CI run; this optimization has not been submitted as a PR.

Follow-up diagnostics now include fixed submission-operation boundaries. The timing test
expects those additional boundaries while preserving correlation and argument-redaction checks.
The home-during-readiness regression now simulates the restart after the first page snapshot,
so it still checks composer readiness after the already-open-page snapshot is reused. Its
failure-before-input assertions are unchanged; the previous setup assumed two navigation snapshots.
