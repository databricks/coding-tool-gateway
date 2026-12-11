- date: 2026-12-11
- test: `tests/test_cowork_routing.py::test_auth_failure_and_missing_config_fail_open`
- kind: caught regression
- PR: #2290

After startup authentication or cache publication failed, a later unchanged prompt
mistook requested routing controls for changed inputs and retried authentication.
Both cases failed when the existing test forbade authentication and validation from
repeated prompt/compaction hooks. Failed authentication now records its input
fingerprint, and automatic refresh requires a changed fingerprint. Empty inventories
also record their inputs so restoring models still recovers routing.
