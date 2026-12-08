- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_empty_live_profile_disables_controls_before_each_main_hook`, `tests/test_cowork_routing.py::test_empty_live_profile_status_off_and_on`
- kind: caught regression
- PR: #2235

Refreshing an active Desktop profile with no models raised before hook dispatch. UserPromptSubmit
and compaction returned `{}` instead of disabled orchestration context, the main hooks left the
session controls on, and the off command lost its response.

The regression failed before the fix with `KeyError: 'hookSpecificOutput'`. Runtime refresh now
keeps an empty inventory, writes the stable session control off before authentication on every
main hook, preserves disabled context and control responses, and reports an on request as not
runnable. Configure-time empty-profile validation remains strict.
