- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts` — failed controls do not commit or reuse an observation
- kind: caught regression
- PR: #2289

The off handler replaced the CLI's actionable control-write error with a generic
permissions guess. Preserve the error detail while retaining routing rollback and
suppressing capture confirmation. Native Claude 2.1.325 reproduced the lost detail.
