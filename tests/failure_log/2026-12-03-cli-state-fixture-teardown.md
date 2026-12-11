- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors`, `tests/test_cowork_routing.py::test_managed_routing_defaults_and_explicit_workspace_controls`, `tests/test_cowork_routing.py::test_configure_switch_keeps_workspace_routing_preferences`
- kind: test bug
- PR: #2051

Linux shard 19 repeated nine Cowork state-persistence failures. Running the CLI and
Cowork tests together reproduced them: the CLI fixture mixed unittest.patch with
pytest monkeypatch, whose later teardown restored a stale mocked `cli.save_state`.
Use the same monkeypatch recorder for the fixture and tests so teardown restores
the real helper. Product behavior and existing persistence assertions are unchanged.
