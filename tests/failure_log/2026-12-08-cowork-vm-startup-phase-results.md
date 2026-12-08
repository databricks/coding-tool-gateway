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

The first controlled lifecycle pair passed both arms, but both force-killed the skill app.
Even the sixty-second wait did not let it exit. Logs show quit began before guest connection
completed. The sequencing candidate restores the original ten-second parent wait and gates
the intermediate skill task's VM startup before shutdown. Regression cases require startup
before termination and preserve failed startup without replaying a task. Native comparison
results belong in the experiment artifacts; cold-start reliability remains a separate lead.
