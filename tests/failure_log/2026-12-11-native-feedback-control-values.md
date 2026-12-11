- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts` manual and automatic saved-control validation cases
- kind: caught regression
- PR: #2289

Manual and automatic feedback treated nonbinary saved routing flags as verified context and hid the controls file from Isaac. Native regressions failed for `yes` and empty binary values. Restore `0`/`1` validation for binary flags while accepting string `ROUTER_POLICIES_VERSION` values; invalid controls retain their path for verification, and valid snapshots preserve their pre-switch values.
