- date: 2026-12-10
- test: `tests/native_claude/mod_tests/register.test.ts::off commits only after preparation completes`, `tests/native_claude/mod_tests/register.test.ts::off commits only after preparation rejects`
- kind: caught regression
- PR: #2289

Both delayed-collector cases failed because the automatic observation commit started before preparation settled. Chain the commit to preparation in the background, retaining the feedback ID and pre-switch routing context while the off command still completes immediately. Rejection also releases the background handoff without failing the routing control.
