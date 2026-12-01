- date: 2026-12-01
- test: `scripts/cowork-inference/test-prepare-task.ps1` model-label cases
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Routing-parent validation accepted exact labels while the UI picker also accepted a label followed by a space. A sibling such as Sonnet 4.6 1M could pass validation and match the picker. Share the matching predicate with inventory validation. PowerShell preparation checks cover exact/prefix matches, unrelated labels, fallback names and ambiguous inventories; these Windows checks were not executed on the Linux Arclet.
