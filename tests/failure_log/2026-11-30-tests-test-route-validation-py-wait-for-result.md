- date: 2026-11-30
- test: `tests/test_route_validation.py::_wait_for_result` (Windows shard 42/64, job 139468568484)
- kind: test bug
- PR: #850

Atomic replacement briefly denied the reader. Reads now retry FileNotFoundError/PermissionError within the existing three-second deadline; persistent denial still fails.
