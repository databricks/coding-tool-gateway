- date: 2026-12-05
- test: macOS Cowork VM warm-up before task legs
- kind: test bug
- PR: #2142

In [run 47503192376](https://github.com/databricks/unity-gateway/actions/runs/47503192376/job/145621652080),
Desktop stopped while the Cowork VM missed its 60-second guest connection deadline and
started workspace reinstallation. The VM's first boot had reconciled guest components and
restarted `coworkd`; the evidence does not prove that this alone caused the timeout.

The baseline inference now waits for fresh VM readiness before Desktop teardown, without
replaying a task or caching the VM. The snapshot recovery in #2139 remains a backstop.
Pure log and budget tests cover parsing and arithmetic; native timeout and task-to-warm-up
integration lack dedicated local tests and require macOS CI validation.
