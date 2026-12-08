- date: 2026-12-01
- test: Native savings startup and distinct-session snapshots
- kind: change detector
- PR: #850

Snapshot equality expected the previous schema. Assertions now require empty routed-agent identities for fresh sessions; usage, baseline and isolation checks remain intact.
