- date: 2026-12-02
- test: `tests/integration/test_ug_codex_routing_metadata.py::test_codex_routing_toggle_without_children_and_repeated_state`
- kind: change detector
- PR: #1989

The journey read session controls after exiting Codex. Launch cleanup now removes
that temporary directory, so Linux and Windows CI raised `FileNotFoundError`
after successful toggles, the final answer, and a normal exit. The native artifact
confirms the completed task and the unchanged repeated-on command.

Check the same controls contents before exiting. Keep the no-op timestamp,
completed-answer, native-history, and per-turn attribution assertions unchanged.
