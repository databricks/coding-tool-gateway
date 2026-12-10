- date: 2026-12-10
- test: `tests/native_claude/mod_tests/register.test.ts` (saved routing with stale process flags)
- kind: caught regression
- PR: #2289

The native off gate ignored CLI-written session controls. Saved OFF with inherited routing ON incorrectly prepared and committed another observation; saved ON with inherited routing OFF skipped a real transition. Bind the gate to the existing merged session-environment reader and cover both mismatches through the native event handlers. The regressions failed before the product fix; collector and controls-file boundaries use fixtures.
