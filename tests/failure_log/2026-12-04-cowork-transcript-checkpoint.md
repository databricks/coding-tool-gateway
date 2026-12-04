- date: 2026-12-04
- test: `Integration / Cowork desktop tasks · macOS · Databricks Hosted · file`
- kind: test bug
- PR: pending

Run 47262687506, job 144806221809 completed the routed task and off phase,
then `/smart-router on` succeeded. The harness indexed the last transcript row's
`uuid` to checkpoint the next turn. Native `last-prompt` and `atis-latch` metadata
followed the command receipt without UUIDs, causing `KeyError: 'uuid'` before the
next task began. The shared evidence reader now selects the latest nonempty
string UUID and fails explicitly when none exists. Offline regressions preserve
metadata rows and cover empty transcripts, absent UUIDs and invalid UUID values.
Task completion, model and routing evidence requirements remain unchanged.
