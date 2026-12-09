- date: 2026-12-09
- test: `tests/native_claude/mod_tests/register.test.ts` (ug:smart-router cases)
- kind: caught regression
- PR: pending

The namespaced command did not reach the toggle, inactive-launch guard, or Isaac
feedback gate. The three alias component cases fail against the original hooks
and pass with both command names matched. The Claude skill now installs the native
command entry too; a native process check verifies on/off with zero model turns.
Four unrelated tool-description component failures reproduce on unchanged code
with the locally installed Claude 2.1.325.
