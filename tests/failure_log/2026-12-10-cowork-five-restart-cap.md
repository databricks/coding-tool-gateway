- date: 2026-12-10
- test: `tests/test_macos_cowork_harness.py::test_native_startup_recovery_can_pass_at_each_bounded_launch`
- kind: caught regression
- PR: #2249

The native startup controller stopped after two launches even when each attempt had a proven
current-launch guest timeout and cleanup confirmed Desktop reaping and ordered VM shutdown. The
bounded recovery contract now permits up to five restarts, while preserving the exact timeout
eligibility checks, fresh neutral startup proof per launch, evidence for each attempt, and the
existing shared 900-second deadline. A sixth failed launch remains fatal and cannot trigger a
seventh.
