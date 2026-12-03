- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors`
- kind: test bug
- PR: pending

Both model-count cases failed after a CLI test overrode its fixture's state writer.
The fixture's patch context restored the real writer before the test's monkeypatch
cleanup restored the mock. Sharing the monkeypatch undo stack restores the real
writer last. A two-test serial sequence reproduces this on main before the fix and
passes afterward; production routing code and persistence assertions are unchanged.
