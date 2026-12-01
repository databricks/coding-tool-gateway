- date: 2026-12-01
- test: `test_activity_capture_tolerates_incomplete_native_transcripts`
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Activity diagnostics parsed raw transcript lines strictly, so blank, BOM or partial records could fail collection and hide the original task error. Reuse the existing tolerant record reader, save the parent transcript before activity capture, and keep error-path collection best effort. Component tests verify artifacts and the preserved original failure without claiming macOS UI execution.
