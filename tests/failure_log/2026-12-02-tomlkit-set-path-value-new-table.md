- date: 2026-12-02
- test: `tests/test_published_agent_config.py::TestWindowsPublishedAgentConfig::test_windows_after_managed_run_per_user_reads_saved_policy_and_delivers_codex_defaults`
- kind: caught regression
- PR: #2032

`managed_files._set_path_value()` assigned a fresh `{}` dict to `node[key]` and continued writing
into that local dict variable instead of re-reading `node[key]`. On a `tomlkit.TOMLDocument`,
assigning `{}` converts it into a new `tomlkit.Table` inside the document, leaving the local dict
disconnected so nested keys under a newly created table were dropped and serialized as an empty
table. Updated `_set_path_value()` to assign `node[key] = {}` and then follow `child = node[key]`
(backported into base PR #2003 before merge; this PR adds the Windows managed-run test that
originally caught the regression).
