- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` / `a failed usage write removes the stale estimate until a later write succeeds`
- kind: change detector
- PR: #2014

Saving after the last tracked response added a legitimate write attempt before
`turn.complete`. Replace the exact write count with assertions that a write was
attempted and the previously persisted snapshot survived. Keep the assertions that
failed saves suppress pricing and display, and a later successful save restores them.
