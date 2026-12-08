- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_empty_live_profile_preserves_disabled_context_and_off`
- kind: caught regression
- PR: #2235

Refreshing an active Desktop profile with no models raised before hook dispatch. UserPromptSubmit
and compaction returned `{}` instead of disabled orchestration context, and the off command lost
its response.

The regression failed before the fix with `KeyError: 'hookSpecificOutput'`. Runtime refresh now
keeps an empty inventory, disables routing before authentication, preserves disabled context and
the off command, and reports an on request as not runnable. Configure-time empty-profile
validation remains strict.
