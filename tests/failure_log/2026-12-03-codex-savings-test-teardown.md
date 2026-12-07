- date: 2026-12-03
- test: `tests/test_codex_savings.py::test_footer_write_failure_recovers_without_losing_valid_usage`
- kind: test bug
- PR: #1989

Windows CI passed the recovery assertions, then failed when fixture teardown
closed accounting still owned by the collector worker. Production stop has a
bounded join and does not guarantee the worker has exited. Join and check the
worker in test cleanup before the fixture releases the same locks. Production
accounting remains owned and closed only by its worker.
