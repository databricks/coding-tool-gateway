- date: 2026-12-10
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_stream_display`
- kind: caught regression
- PR: #2235

Parallel child recoveries superseded each other's valid status responses because every status call
advanced `controlVersion`, leaving one child on the default model. A status started during an
explicit off could also finish after the off and re-enable routing with stale state. The native
controls fence now advances for explicit actions and rejects status replies read during or before
those actions. Regressions cover both routed child models, off/on priority, and retry after a failed
status response.
