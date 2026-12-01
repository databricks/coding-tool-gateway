- date: 2026-11-30
- test: `test_failed_usage_save_keeps_prior_snapshots`
- kind: test bug
- PR: #850

The regression expected OSError, but the atomic writer correctly exposes RuntimeError with the original filesystem error as its cause.
