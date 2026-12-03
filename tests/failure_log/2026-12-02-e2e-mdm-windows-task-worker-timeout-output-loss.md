- date: 2026-12-02
- test: `tests/e2e_mdm_windows/task-worker.ps1` timeout output handling
- kind: test bug
- PR: #1713

Run 46940688541 (job 143674692637, first calibration dispatch at the merged head 3d629373) failed with only "Child process timed out; terminating task job." after 30 minutes: the worker's timeout path sent stdout = '' and discarded everything the child had printed, and a descendant holding the redirected handles could keep the completion wait running for the whole task budget after the child exited. The worker now captures stdout/stderr line-by-line through a ConcurrentQueue, returns the captured lines on every exit path, and ends the stream wait 30 seconds after the child exits. The provisioning output that run lost was never recoverable; the next failure will print it.
