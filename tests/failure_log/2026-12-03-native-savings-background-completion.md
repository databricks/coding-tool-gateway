- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` — a late background completion refreshes the compact cost line
- kind: caught regression
- PR: #2014

A request finishing after the last turn completion left the published estimate pending.
The native component test reproduced the failure after removing its extra turn-complete
event. Flush accepted usage when the last pending request finishes, and require the
routed background child's usage and non-pending publication without another turn.
