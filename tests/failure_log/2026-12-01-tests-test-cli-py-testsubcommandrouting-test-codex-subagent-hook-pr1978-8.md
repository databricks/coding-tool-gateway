- date: 2026-12-01
- test: `tests/test_cli.py::TestSubcommandRouting::test_codex_subagent_hook_derives_token_file_from_session_controls`
- kind: caught regression
- PR: #1978

Codex hashes the normalized hook command for trust, so a random token-file argument changed approval each launch; hooks now derive the file from session controls.
