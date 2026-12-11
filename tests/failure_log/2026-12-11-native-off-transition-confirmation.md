- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts` (routing-off observation confirmation)
- kind: caught regression
- PR: #2289

The observation wrapper inferred successful controls from an exact command reply, so decorating that reply dropped the commit despite a completed off transition. Confirmation now runs directly after successful controls using the invocation's prepared observation. Native coverage retains failed-control and retry checks and adds a failed off after a successful off/on cycle; a reply-decoration mutation check exercises the removed text dependency.
