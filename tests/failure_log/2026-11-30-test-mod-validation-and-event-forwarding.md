- date: 2026-11-30
- test: `test_mod_validation_and_event_forwarding` (jobs 142117599538, 142162864784)
- kind: test bug
- PR: #850

The native command runs all mod files serially. On CI's four workers/four CPUs it exceeded 30 seconds before starting the savings file. Schedule every file as its own pytest case, preserving all assertions, the per-invocation deadline and full timeout diagnostics.
