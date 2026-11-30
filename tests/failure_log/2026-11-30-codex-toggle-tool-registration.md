- date: 2026-11-30
- test: `tests/test_smart_router_feedback.py` root registration and `tests/test_codex_metadata.py` command/tool/Auto registration
- kind: change detector
- PR: #1954

Native commands now call the shared routing operation directly and new threads intentionally receive no toggle tool. Registration checks now require absence of the tool while preserving unrelated caller tools; saved-tool authorization, feedback, delivery, and native command outcomes remain covered.
