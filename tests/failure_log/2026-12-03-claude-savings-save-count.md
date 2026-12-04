- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` / `a failed usage write removes the stale estimate until a later write succeeds`
- kind: change detector
- PR: #2014

Saving after the last tracked response added a legitimate write attempt before
`turn.complete`, so the fixture saw three attempts instead of exactly two. Replace
the exact count with an attempted write, unchanged saved snapshot bytes, and the
completed request's persisted output tokens after recovery. Keep the assertions that
failed saves suppress pricing and display, and a later successful save restores them.
