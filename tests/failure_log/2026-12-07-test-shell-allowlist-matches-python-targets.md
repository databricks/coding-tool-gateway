- date: 2026-12-07
- test: `tests/test_managed_files.py::TestSudoReplace::test_shell_allowlist_matches_python_targets`
- kind: caught regression
- PR: none yet (branch w305-ucode-ua-entrypoint)

The branch added `ug-headers/hooks/user-agent.ts` and `ug-smart-router-recipe/hooks/user-agent.ts`
to `CLAUDE_HEADER_MOD_FILES` but not to the root sudo worker's `target_is_allowed` list in
`managed_replace.sh`, so `ug configure` would have been refused those writes on Linux and macOS.
The four Linux and macOS targets were added to the shell allowlist (the fix is in `src/`).
