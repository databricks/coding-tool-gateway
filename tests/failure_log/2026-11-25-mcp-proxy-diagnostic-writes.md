- date: 2026-11-25
- test: MCP proxy diagnostic writes
- kind: caught regression
- PR: #1830

The new transport diagnostics synchronously flushed backend logs on the shared event loop, so a blocked log stream could delay session initialization. A background writer preserves event timestamps and keeps session callbacks nonblocking; a blocked-stream regression covers the path. This potential delay is not proven to have caused the CUJ 3 failure.
