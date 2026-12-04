- date: 2026-11-25
- test: `tests/test_agent_codex.py::TestCodexManagedConfig::test_desktop_relay_preserves_user_provider_and_dry_run`
- kind: test bug
- PR: #1830

At the default 80-column Rich width, a long temporary path wraps `model provider` across lines and makes the unchanged contiguous-text assertion fail. The test now fixes its console width and exercises a long path aligned to the original wrap boundary.
