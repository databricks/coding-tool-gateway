- date: 2026-11-25
- test: Cowork diagnostic callback redaction
- kind: test bug
- PR: #1830

A synthetic diagnostic containing OAuth `code` and `state` query parameters retained their values. Diagnostic text now redacts both before VM-log capture; no real callback values were needed for the regression.
