- date: 2026-12-11
- test: `tests/test_codex_metadata.py` selector cancellation and turn-state cleanup cases
- kind: change detector
- PR: #2289

The tests forced the removed routing-off reason loop through a mocked result. Selector cancellation now exercises the real manual model-picker flow, including stale replies, disconnects and inference completion. Turn-state cleanup uses the real cancel tool and repeated completion messages.
