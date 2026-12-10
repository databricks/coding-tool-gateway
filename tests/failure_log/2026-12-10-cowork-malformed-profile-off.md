- date: 2026-12-10
- test: `tests/test_cowork_routing.py::test_malformed_live_profile_preserves_off_and_disabled_context`
- kind: caught regression
- PR: #2235

Null model lists and array-valued headers raised before control dispatch, so off
returned an empty response and left enabled session controls unchanged. Those two
cases failed before the fix; the non-list object model case already passed.

Malformed model/header containers now use the existing unavailable-inventory
path. Off persists at the generated session-controls path; prompt and compaction
return disabled context without authentication. Restoring the valid profile does
not undo explicit off. Configure-time invalid inventories remain rejected.
