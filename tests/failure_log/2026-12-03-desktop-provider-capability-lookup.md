- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_discovery_and_native_headers_use_same_source`
- kind: change detector
- PR: pending (AIGTWY-5758 provider follow-up)

An opaque provider target now checks the workspace catalog for alias support. Updated the expected capability read while preserving the provider/schema source headers and returned inventory assertions.
