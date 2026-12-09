- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_native_startup_recovery_controller_retries_only_exact_current_launch_timeout`
- kind: caught regression
- PR: #2249

A relay launch can start with no VM log, then create a new log after the launch checkpoint. Recovery previously required a pre-existing checkpointed file, so it withheld the single retry even when the new file and its native 60-second timeout could be tied to the current launch. The harness records absence and parent identity before launch, plus paired wall/monotonic snapshots at checkpoint and observation. It accepts the new log only when those clocks remain continuous, birth time falls inside the observation interval, the file is regular, the parent identity is unchanged, and open-file/path inodes match. Missing snapshots, clock discontinuity, and stale or future birth times block retry. Continuity check applies only between snapshots; it cannot detect a clock rollback before the checkpoint.

The same attempt artifact now records sanitized startup-probe exception type, detail, and failure stage. Sample 1 remains a preflight failure with no retry: its exact cause cannot be recovered from the older artifact, and no native 60-second timeout was observed.
