- date: 2026-11-25
- test: MCP transport diagnostic log readiness and size
- kind: caught regression
- PR: #1830

Polly identified asynchronous log readiness and unbounded tracing. Tests wait for correlated events; opt-in tracing uses a bounded queue and a capped private log, reports trailing drops, flushes on idle shutdown, and preserves existing HTTP trace callbacks and backend stderr.
