- date: 2026-12-08
- test: `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[register.test.ts]` ("a launch without routing still answers off and logs"), `tests/native_claude/test_mod.py::test_mod_validation_and_event_forwarding[routing-logs.test.ts]` ("unrouted launch declines logs and usage includes logs")
- kind: caught regression
- PR: #2216

An off-start session is meant to answer `/smart-router logs` with "Smart Router logs are
available while routing is on." (the register handler and its new test say so), but
routing-logs.ts intercepts the `logs` args first and still returned the old "was not
enabled" gate text, so the intended reply never reached the user. Fixed in
`src/ucode/agents/claude_mods/routing-logs.ts`; the unrouted-logs expectation follows.
