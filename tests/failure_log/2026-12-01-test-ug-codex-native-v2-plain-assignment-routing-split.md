- date: 2026-12-01
- test: `test_ug_codex_native_v2_plain_assignment_routing[split]`
- kind: test bug
- PR: #1969

Job 142053623900: the child read `99127e`, but the parent returned `99127`; the test now checks the completed file-read tool and its routed child turn rather than requiring the model to copy the value.
