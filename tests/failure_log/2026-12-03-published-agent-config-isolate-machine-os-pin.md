- date: 2026-12-03
- test: `tests/test_published_agent_config.py::TestCodexFiles`
- kind: test bug
- PR: #2032

`tests/test_published_agent_config.py::isolate_machine` patched POSIX-only path constants
without pinning `current_os` to `OS.LINUX`. Once PR #2032 enabled the Windows branch inside
`published_agent_config.plan_agents()`, existing POSIX test classes (`TestCodexFiles`, `TestRun`,
`TestGlobalCli`, `TestAfterPublishedAgentConfig`) ran the Windows code path on Windows CI runners.
Pinned `current_os` to `OS.LINUX` in `isolate_machine` (Windows tests override it to `OS.WINDOWS`).
