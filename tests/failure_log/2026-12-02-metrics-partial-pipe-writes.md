- date: 2026-12-02
- test: `tests/test_metrics.py::test_partial_pipe_writes_preserve_complete_batches`
- kind: test bug
- PR: this PR

A Windows run timed out with a partial frame pending while using an unbuffered reader; a buffered reader and progress signaling replace the timing-dependent loop while retaining complete-batch checks.
