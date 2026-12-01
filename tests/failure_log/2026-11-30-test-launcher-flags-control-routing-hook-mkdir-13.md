- date: 2026-11-30
- test: `test_launcher_flags_control_routing_hook[mkdir-13]`
- kind: change detector
- PR: #850

Session writes no longer create a missing parent. The denial case now injects EACCES at atomic replacement, preserving the failure and saved-control assertions.
