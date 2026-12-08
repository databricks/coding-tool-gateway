- date: 2026-12-03
- test: `tests/test_macos_cowork_harness.py::test_terminal_forwards_only_the_probe_environment`
- kind: test bug
- PR: #1958

The macOS native harness omitted `UG_COWORK_VERIFY_MODEL` from its explicit Terminal
environment. An already-running Terminal could lose the caller's model expectation,
letting file and skill checks pass after a fallback to a different model. Forward the
optional expectation alongside the requested model. The component regression fails
without the forwarding fix for both relay and ordinary provider inputs, preserves
the unset case, and still excludes unrelated secrets. Native Desktop was not run locally.
