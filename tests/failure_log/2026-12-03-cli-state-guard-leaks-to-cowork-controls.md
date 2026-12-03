- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_cli_controls_without_workspace_skills_or_connectors`
- kind: test bug
- PR: #2061

Both model-count cases failed after a CLI test overrode its fixture's state writer.
The fixture's patch context restored the real writer before the test's monkeypatch
cleanup restored the mock. The shared undo-stack fix landed in #2003. This PR adds
`test_cli_state_guard_restores_real_cowork_persistence`, which runs the CLI override
before the existing Cowork on/off journey in one serial process. It fails with the
original fixture and passes with the corrected fixture from main.
