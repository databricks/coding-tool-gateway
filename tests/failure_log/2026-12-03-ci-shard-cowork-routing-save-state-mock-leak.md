- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors` (CI shard Unit tests Linux 19/24, head e91d7e4c; 7 cowork tests in the shard)
- kind: test bug
- PR: #2038

`Unit tests · Linux · 19/24` failed with `cowork-smart-routing on` exiting 0 but leaving the
enabled state key False. Any `tests/test_cli.py` test that rebinds `save_state` through
`_stub_deps` leaves `ucode.cli.save_state` bound to a MagicMock for the rest of the worker:
`no_state_writes` stubbed it with a patch context manager, so its restore ran before the test's
monkeypatch teardown, which put the mock back. The mock is invisible inside `test_cli.py` (the
autouse fixture re-stubs every test) and only breaks whichever file runs next in the same worker,
so it surfaced when this PR's new loopback tests shifted the time-balanced CI shard composition
and `test_cowork_routing.py` landed after `test_cli.py`. Reproduces on `main` by running one
`TestConfigureSharedStateUsePat` test before the cowork file in one process. Fixed by moving the
`no_state_writes` stubs onto the shared monkeypatch stack, so a test's own rebinding unwinds first.
No product change.
