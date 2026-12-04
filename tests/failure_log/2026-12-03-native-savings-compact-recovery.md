- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` — a missing estimate interval requires a fresh reader before hiding savings
- kind: caught regression
- PR: #2014

Stopping estimate refresh retained compact state, so a later valid estimate initially
hid the banner even with an expired reader receipt. Reset compact state when refresh
stops or savings turns off. The native component test reproduced the hidden recovery
banner and requires a fresh acknowledgement before it can collapse again.
