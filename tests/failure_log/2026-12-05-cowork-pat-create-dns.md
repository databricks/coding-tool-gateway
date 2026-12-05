- date: 2026-12-05
- test: `Cowork desktop tasks · macOS · Anthropic relay MPS · mcp`
- kind: test bug
- PR: #2144

Run 47538208956, job 145730408107 failed during baseline setup, before task
preparation or prompt submission. Artifact
`cowork-inference-macos-anthropic-relay-mcp/desktop-pat-stderr.txt` records
`socket.gaierror: [Errno 8] nodename nor servname provided, or not known`, wrapped
in URLError, while connecting to the PAT-create endpoint. No task or native
transcript exists in that artifact. The prompt-nonce change was not reached.

Permit three DNS-only creation attempts with short backoff. Unlike response loss,
DNS failure precedes sending the request. HTTP, TLS, timeout and ambiguous failures
remain single-attempt; persistent DNS failure writes no credential state. Shared
component checks cover recovery, exhaustion and these negative controls; they do
not establish live DNS recovery. Existing request/probe/job deadlines are unchanged.
