- date: 2026-12-01
- test: `TestLaunchCodex::test_owns_app_server_interposer_and_tui_lifecycle`
- kind: test bug
- PR: #850

Omnigent cases waited three seconds for deliberately absent startup validation. Observe the real startup call boundary instead; retain the positive deadline and all lifecycle cases.
