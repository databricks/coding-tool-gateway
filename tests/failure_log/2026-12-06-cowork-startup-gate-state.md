- date: 2026-12-06
- test: `tests/test_macos_cowork_harness.py::test_ready_before_inference_gates_second_launch_submission[starting]`
- kind: test bug
- PR: #2164

The new starting-without-readiness case incorrectly expected no startup observation.
Assert its starting state while retaining the failure, no-submission, and cleanup checks.
