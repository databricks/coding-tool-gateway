- date: 2026-12-03
- test: `tests/test_cuj_evidence.py::test_recorder_retargets_machine_mcp_urls_with_session`
- kind: test bug
- PR: #2011

The offline recorder test failed on Windows because its fake copy read a staged `NamedTemporaryFile` while that file was still open. Close the file before copying it, then remove it in a `finally` block. The live CUJ remains limited to disposable POSIX runners.
