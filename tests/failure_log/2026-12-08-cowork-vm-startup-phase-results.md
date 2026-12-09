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

An isolated native comparison found all six original/longer-parent-wait attempts force-killed
the intermediate skill app. Gating skill VM startup before shutdown allowed clean parent
exit in both successful sequencing attempts, with the original ten-second termination wait.
One of three sequencing attempts still failed native guest startup; this change does not
establish that the vendor handshake flake is fixed. Regression cases preserve that failure
without replaying inference or running dependent routing checks.
