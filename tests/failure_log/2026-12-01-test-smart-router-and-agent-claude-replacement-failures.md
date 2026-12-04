- date: 2026-12-01
- test: `tests/test_smart_router.py::test_launcher_flags_control_routing_hook` and `tests/test_agent_claude.py::TestEnsureHooksModulesGate::test_failure_does_not_raise_or_change_file` replacement failures
- kind: change detector
- PR: #1971

Inject errors at the cross-platform replacement boundary rather than POSIX-only os.replace; permission/disk-full diagnostics and unchanged-file assertions are preserved.
