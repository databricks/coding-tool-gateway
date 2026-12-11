- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts` saved routing controls
- kind: caught regression
- PR: #2289

Valid saved controls include savings, Auto and policy-version values. The capture snapshot rejected those keys and could retain stale process flags while the controls file changed to off. Accept the same string-valued keys as the session controls reader and freeze them before switching off. The native test failed with the full saved control set and verifies the retained routing state and policy version.
