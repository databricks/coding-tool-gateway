- date: 2026-12-10
- test: `tests/test_macos_cowork_harness.py::test_startup_retry_submits_fresh_neutral_task_per_launch_without_replaying_measured_task`
- kind: caught regression
- PR: #2249

The native retry path launched a second Desktop process and waited for VM readiness without
opening Cowork or submitting a new neutral readiness task. Attempt results could also inherit
`taskPassed` from the first launch. Each attempt now opens a fresh Cowork task, selects the
configured model, and requires its own completed neutral response before the current launch's VM
gate. Regressions cover successful recovery, failed second bootstrap, distinct prompts, preserved
first-attempt cleanup evidence, and no replay of the measured task. Native CI was not rerun.
