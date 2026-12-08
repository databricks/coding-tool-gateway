- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_configure_switch_keeps_workspace_routing_preferences`
- kind: test bug
- PR: #2071

`tests/test_agents_commands.py::no_state_writes` restored its `patch` objects before
`monkeypatch` undid a test's replacement of `ucode.cli.save_state`. That left a stale
`MagicMock` in the worker: configure returned the destination preferences without
persisting them, so Cowork status read the source preferences. All four cases fail
when run after `test_destination_does_not_inherit_source_list`, and pass alone.
Use the same `monkeypatch` stack for the fixture and test so teardown is LIFO.
The generic teardown guard now catches this fixture directly; its arbitrary-symbol
meta-tests preserve the regression check without another cross-file subprocess case.
