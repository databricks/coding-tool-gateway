- date: 2026-12-10
- test: `tests/test_macos_cowork_harness.py::test_startup_retry_submits_fresh_neutral_task_per_launch_without_replaying_measured_task`
- kind: caught regression
- PR: #2249

Successful compact startup-attempt results omitted the readiness gate's current-launch timeline.
The serializer then emitted false proof and completeness defaults even when the attempt artifact
contained a complete, proven timeline. The success result now carries the exact gate snapshot and
optional proof into the existing bounded serializer. Missing and unproven values remain unproven;
normal success does not gain a synthetic birth-time proof. Readiness and retry gates are unchanged.
