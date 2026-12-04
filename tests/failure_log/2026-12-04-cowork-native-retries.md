- date: 2026-12-04
- test: `Cowork desktop tasks · macOS · Anthropic relay MPS · mcp`
- kind: provider response / adapter defect
- PR: #2083

The linked PR identifies the observed run, not a proven product regression:
https://github.com/databricks/unity-gateway/actions/runs/47275609611/job/144849030726
completed configure, inference and connector setup. The native search then received
an HTTP200 MCP error: Barnacle reverse-proxy connection refused (os error111).
The strict successful-result/official-URL assertion correctly failed; budgets passed.
The remote listener and recovery are unproven. CLI preinstallation changed no search code.

At the user's request, all native Cowork tests receive one retry after safe cleanup,
with separate first-attempt evidence and fresh Desktop/task state. Setup/credential,
cleanup and policy-restoration failures remain fatal; success assertions and budgets
are unchanged. Native retries and recovery of this remote failure remain unverified.
