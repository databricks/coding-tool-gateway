- date: 2026-12-11
- test: `tests/test_cowork_routing.py::test_profile_edit_validates_before_orchestration`, `tests/test_cowork_routing.py::test_empty_profile_hooks_return_disabled_without_errors`
- kind: caught regression
- PR: #2290

Live profile edits changed the validation-cache path, so prompt and compaction hooks
lost the successful session verdict and disabled orchestration. Empty profiles also
raised on every hook, breaking status and reporting normal unavailability as failure.
All three regression cases failed before the fix. Keep the session verdict at its
stable identity and record its candidate fingerprint for routing revalidation. Empty
inventories return disabled results without authentication or failure metrics.
The context regression now also requires the refreshed verdict to match current candidates
before orchestration becomes active.
