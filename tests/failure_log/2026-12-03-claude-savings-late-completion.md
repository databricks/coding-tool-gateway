- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` / `a late background completion refreshes the compact cost line`
- kind: caught regression
- PR: #2014

A child completing after the parent's final `turn.complete` left its accepted usage
unsaved and the compact estimate pending until another turn. Removing the test's
extra turn-complete event reproduced the failure on 6c118890, with one persisted
pending step after the child completed. Flush asynchronously when the last tracked
step completes, and require the routed child's usage and non-pending publication
without another turn.
