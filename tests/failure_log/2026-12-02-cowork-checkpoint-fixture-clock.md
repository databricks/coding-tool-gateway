- date: 2026-12-02
- test: `tests/test_cowork_session_evidence.py::test_followup_routing_checks_only_the_checkpointed_turn`
- kind: test bug
- PR: #1998

Linux shard 16/24 in CI run 46895958830 returned pending despite complete fixture
evidence. The test used datetime.now() as its start boundary and depended on the
subsequent file mtime being at least that precise timestamp. Filesystem timestamp
precision can exclude the fixture. Use a fixed past start, as neighboring native
session fixtures do; this case tests checkpoint/history isolation. Its completed
file/child assertions and rejection of any new disabled routing decision remain.
