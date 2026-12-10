- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_empty_profile_recovery_preserves_session_off_and_context`, `tests/test_cowork_routing.py::test_disabled_empty_profile_creates_no_controls`
- kind: caught regression
- PR: #2235

A temporarily empty profile permanently disabled the session and rewrote controls on every hook,
including sessions whose workspace preference was already off. Repeated-write and absent-file
assertions failed before the fix.

Automatic suspension now records the pending enable request separately from the effective native
routing flag. Successful validation restores that request when models return; explicit off cancels
recovery. Already-suspended and explicitly disabled controls are not rewritten.
