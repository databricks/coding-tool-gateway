- date: 2026-12-10
- test: `tests/test_smart_router_feedback.py::test_native_off_command_authorization_cannot_be_reused`
- kind: change detector
- PR: unpublished

Consuming an authorized off command now changes controls immediately. The test accounts for that first transition and still rejects a reused or completed turn's authorization.
