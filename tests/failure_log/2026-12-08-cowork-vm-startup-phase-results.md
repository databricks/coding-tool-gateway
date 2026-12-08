- date: 2026-12-08
- test: `tests/test_macos_cowork_harness.py::test_routing_capabilities_gate_after_successful_task_before_toggles`
- kind: test bug
- PR: #2173

The PR field identifies the original startup gate; this follow-up has no PR yet.
Scheduled macOS jobs completed file reads and correctly routed native children, then failed
Desktop's VM guest handshake. Overall failure was correct, but the report erased the
successful task verdict. Preserve task success separately, identify the failed phase, and
retain strict startup and overall failures. Regression cases verify that failed startup
cannot run session controls or become a successful journey.

The lifecycle experiment compares the original ten-second teardown with a bounded
sixty-second graceful app-termination wait. Both retain forced kill and reap for an unresponsive app.
Waiting for the parent process does not prove VM or descendant-process shutdown.
This is an unproven mitigation for repeated app lifetimes, not a claim to fix first-launch
guest handshake failures. Native comparison results belong in the experiment artifacts.
