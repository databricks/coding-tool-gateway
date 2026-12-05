- date: 2026-12-05
- test: `scripts/cowork-inference/test-task.ps1 -Capability routing`
- kind: pending investigation
- PR: #2126

In scheduled run 47466790883, job 145505561794, the Windows routing parent
misread two successful child results containing the `routing-proof-...` file value
as routing metadata and started a third child. That child stalled and the parent
never completed. The reason for the stall remains unknown.

Use the ordinary invoice-style value already used by the macOS routing fixture,
while retaining a fresh hidden ID, the same prompt, and all completion and routing
checks. This removes the observed probe-like token but cannot guarantee a parent
will stop delegating or fix the unknown child stall. The Windows preparation
self-check covers both routing modes. [Windows CI run 47483032002](https://github.com/databricks/unity-gateway/actions/runs/47483032002/job/145558626734)
passed both routing phases with one delegation each; a single pass does not prove
the flake is fixed.
