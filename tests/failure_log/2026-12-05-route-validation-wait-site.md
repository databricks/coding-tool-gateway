- date: 2026-12-05
- test: `scripts/cowork-inference/macos/terminal.py --capability routing-on`
- kind: pending investigation
- PR: #2148

Main CI run 47540732048, job 145738256237 failed with no real Smart Router
decision. Session `5fe7ed06-bd10-45c5-b186-28118cf71198` recorded validation
`990ba2a0ed1c4ceebcddb134cfe9fd54` timing out at 10004 ms. The connection
phase was still pending at 9816 ms, with no TLS, response headers or request ID.
The existing trace combines DNS and TCP, so it cannot identify which blocked.

This is diagnostics only, not a repair of the network failure. At the existing
validation deadline, sample the worker's Python frame chain and emit only an
allowlisted network function name. `socket.getaddrinfo` identifies resolution;
`socket.create_connection` identifies the connection helper after resolution.
A worker that already exited reports `not-running`; unsupported or denied stack
inspection reports `unavailable`. No locals, source lines, paths, hostnames or
arbitrary function names are emitted. A sample is instantaneous and can miss a
transition; it is not an independently measured DNS or TCP duration.

Cowork already copies `validation_diagnostics` into the session journal and
`result.json` in the `cowork-inference-macos-databricks-file` artifact. On the next
failure, correlate `probe_wait` with the existing validation/session identifiers,
phase timings and workflow job. Claude Code and Codex use the same validator;
no new capture path, configuration, timeout or retry is introduced.

Real loopback body stalls exercise both transports through the deadline and
published verdict file. Separate checks cover exited/non-network threads and
audit denial. No monkeypatch tests are added. A DNS/TCP stall and native macOS
capture have not been reproduced locally; the historical failure remains open.
