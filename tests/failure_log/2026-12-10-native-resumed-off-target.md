- date: 2026-12-10
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[register.test.ts]`
- kind: caught regression
- PR: #2289

Resumed Claude sessions sent a null automatic-observation run ID without looking up their prior task. Resolve the target in the background before preparation, keeping routing off immediate and both handoffs bound to the captured session, task and routing context. Native cases cover delayed successful, empty and failed inspection, a later prompt during inspection, and bypassing inspection when a prompt was already observed.
