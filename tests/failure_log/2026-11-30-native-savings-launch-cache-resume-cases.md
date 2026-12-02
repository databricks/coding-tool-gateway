- date: 2026-11-30
- test: Native savings launch cache/resume cases
- kind: change detector
- PR: #850

Prices now live in each launch directory. Assert the actual launch path and its exit cleanup; keep failed-refresh preservation within that launch and durable usage across real exit/resume.
