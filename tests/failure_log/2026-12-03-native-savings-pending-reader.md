- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts`
- kind: caught regression
- PR: #2014

A long request removed the publication an active cost-line reader needed to renew its
receipt, so the full banner reappeared at completion. Keep the reader acknowledgement
while omitting the pending amount. Preserve the last completed estimate for full-banner
users, including when another turn saves pending work. Native fixtures reproduce both
failures and check that redraws no longer read the receipt file.
