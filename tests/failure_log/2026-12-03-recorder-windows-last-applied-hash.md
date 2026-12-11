- date: 2026-12-03
- test: `tests/test_cuj_evidence.py::test_recorder_retargets_machine_mcp_urls_with_session`
- kind: test bug
- PR: #2011

The Windows unit shard found that the CUJ recorder hashed UTF-8 text before Windows newline translation, while the managed file and last-applied snapshot contained CRLF bytes. The recorder now hashes the written snapshot bytes, and the test checks that the snapshot and managed file have identical bytes.
