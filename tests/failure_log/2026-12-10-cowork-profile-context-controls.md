- date: 2026-12-10
- test: `tests/test_cowork_routing.py::test_profile_edit_revalidates_before_next_orchestration`, `tests/test_cowork_routing.py::test_cached_profile_recovery_restores_controls_before_active_context`
- kind: caught regression
- PR: #2235

Prompt and compaction returned disabled context after a model/provider edit while
the effective controls flag remained on. Returning to a supported cached profile
could produce the opposite mismatch: active context with an effective off flag.
Both events failed in each direction before the fix (four failed cases).

Context hooks now suspend controls for missing or rejected verdicts and restore
requested routing for supported cached verdicts before returning active context.
The checks forbid authentication, validation and routing I/O, inspect persisted
controls, and verify explicit off remains off after cached recovery.
