- date: 2026-12-01
- test: Native debug cancellation during capture
- kind: caught regression
- PR: #1982

A plugin-initiated pane close bypasses its own close hook. The Close button
now cancels the investigation before closing.
