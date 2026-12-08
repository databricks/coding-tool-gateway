- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_invalid_session_controls_disable_routing_until_explicit_on`, `tests/native_claude/test_mod.py::test_recipe_mod_validation_and_merge`
- kind: caught regression
- PR: #1998

Malformed or unreadable task controls made Python fall back to the enabled workspace
preference while the managed recipe module stamped DISABLED. Some valid JSON shapes
without a valid flag made both readers inherit enabled state instead. Existing invalid
controls now disable routing and orchestration, and the native module accepts only the
explicit string "1" for enabled Cowork attribution. Both readers are tested with broken
JSON, non-object JSON, missing/invalid flags and read failures, followed by recovery via
valid enabled controls. Other Claude CLI launches retain their existing fallback.
