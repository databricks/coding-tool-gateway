- date: 2026-12-03
- test: `tests/test_macos_cowork_harness.py::test_canonical_model_selects_its_desktop_wire_id`
- kind: change detector
- PR: #2052

The native probe now expects numeric opaque provider IDs. Updated the profile fixture
with explicit provider wire IDs; expanded the subprocess helper check to cover the
provider flag while retaining the existing hosted/Claude cases.
