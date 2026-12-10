- date: 2026-12-10
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding`
- kind: test bug
- PR: unpublished

The added native callback fixture read stdin from the wrong event property and registered competing process handlers. It now reads the actual event shape and records the distinct handoffs; the real pinned Claude mod runner passes.
