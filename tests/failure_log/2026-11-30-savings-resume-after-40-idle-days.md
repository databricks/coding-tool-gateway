- date: 2026-11-30
- test: Savings resume after 40 idle days (Polly 7290020767)
- kind: caught regression
- PR: #850

Loading restored expired totals and the next write refreshed them before cleanup. Check native file mtime against the 30-day window before loading. Recent snapshots retain totals and baseline history; expired snapshots start fresh, and unknown metadata preserves the file without displaying savings.
