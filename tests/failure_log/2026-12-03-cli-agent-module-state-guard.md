- date: 2026-12-03
- test: `tests/test_cli.py::test_state_write_guard_preserves_agent_settings`
- kind: test bug
- PR: #2061

The first draft patched a separately imported `ucode.agents.__init__` module,
leaving the canonical agent module's writer active. The new regression seeds real
isolated settings, calls `ucode.agents.save_state`, and requires those settings to
remain unchanged. It fails against that draft and passes with main's corrected
`ucode.agents` target from #2003; this PR preserves the upstream fixture.
