- date: 2026-11-21
- test: `tests/test_smart_router_feedback.py::test_native_rejects_unbound_sessions`
- kind: test bug
- PR: #1823

parametrize id built from `uuid4()` broke pytest-xdist collection; now a fixed id
