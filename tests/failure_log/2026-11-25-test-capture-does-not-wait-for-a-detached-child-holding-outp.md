- date: 2026-11-25
- test: `tests/test_e2e_user_agent.py::test_capture_does_not_wait_for_a_detached_child_holding_output`
- kind: test bug
- PR: #1830

Polly reproduced an unbounded pipe-reader join when a detached descendant inherited stdout; temporary files remove that wait. In Windows job 138980016449 the regression's PID-based cleanup then hit WinError 87 after taskkill had already removed the child; teardown now releases the child via a local condition instead.
