- date: 2026-12-04
- test: `tests/test_cowork_routing.py::test_managed_routing_defaults_and_explicit_workspace_controls`
- kind: test bug
- PR: #2074

`tests/test_agents_commands.py::no_state_writes` (`autouse=True`) patched `ucode.cli.save_state`
with `unittest.mock.patch` while `TestConfigureSharedStateWorkspaceIsolation._configure` also
patched `ucode.cli.save_state` via `monkeypatch`. Because `monkeypatch` tore down after
`no_state_writes`, it restored the autouse fixture's `MagicMock` onto `ucode.cli.save_state` for
the rest of the xdist worker, causing later `test_cowork_routing.py` CLI tests in Linux shard
17/24 to fail. Switched `no_state_writes` to `monkeypatch.setattr` and removed the redundant patch.
