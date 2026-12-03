- date: 2026-12-03
- test: `tests/test_cuj_evidence.py::test_recorder_retargets_machine_mcp_urls_with_session`
- kind: test bug
- PR: #2011

The new recorder test assumed its `.ucode` directory did not exist. The shared pytest fixture had already created it, so the test failed before exercising the recorder. Allow the directory to exist.
