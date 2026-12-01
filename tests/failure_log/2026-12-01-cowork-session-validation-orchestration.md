- date: 2026-12-01
- test: `tests/test_cowork_routing.py::test_session_validation_disables_unsupported_models`
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Rejected session validation disabled child routing but prompt and compaction hooks still injected active orchestration from the saved workspace preference. Both unsupported-list and timeout cases failed before the fix. Read the same session/config-specific cached verdict when building context and return disabled orchestration for a rejected session without reauthenticating or validating again. Another validated session and the saved enabled preference remain independent. Enable-time validation was removed as requested; Desktop owns runtime model eligibility checks.
