- date: 2026-12-04
- test: `Unit tests · Linux · 5/24` in run `47260726413`
- kind: test bug
- PR: #2077

All 3,324 executed tests passed (six skipped), but the shard exceeded its 55s
run budget at 62.612s. Linux weights for the changed smart-routing config and CUJ
evidence files were stale zeros, concentrating their 611 tests in an already
oversized shard. Refreshed only those two file weights and counts from this run's
validated `unit-test-times` artifact (3.22s/501 and 2.27s/110). The unchanged
planner now assigns them to shards 9 and 15 and reduces shard 5's estimated test
count from 3,332 to 2,352. Budgets and test coverage remain unchanged.
