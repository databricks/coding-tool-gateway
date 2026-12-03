- date: 2026-12-03
- test: `tests/test_configure_managed_writes.py::test_revert_cli_*`
- kind: change detector
- PR: #2011

The revert result changed from a client-keyed dict with a cleanup-failure sentinel to a named result with separate fields. These CLI tests mocked the old return shape, so CI raised `AttributeError` before checking managed-file behavior. Their fixtures now return the new result shape.
