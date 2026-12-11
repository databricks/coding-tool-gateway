- date: 2026-12-11
- test: `tests/native_claude/test_cowork_display.py::test_native_cowork_stream_display`
- kind: caught regression
- PR: #2290

Native status cached routing off during profile unavailability and discarded later
valid selections. Recovery now refreshes controls before applying a selection.
Explicit commands invalidate older selections; serialized control publication keeps
stale responses from overriding off, while parallel recovery remains independent.

Five added native cases failed before the fix: recovery, parallel recovery,
failed-status retry, off then on, and off during recovery. Both Claude 2.1.325
wrappers pass, including all 17 extension cases. Controlled responses establish
native protocol behavior, not live Desktop or gateway inference.
