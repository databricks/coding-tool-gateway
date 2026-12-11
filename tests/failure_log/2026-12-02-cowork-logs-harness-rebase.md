- date: 2026-12-02
- test: macOS Cowork logs harness formatting and parse checks
- kind: test bug
- PR: #1997

A rebase resolution retained a closing conflict marker in the logs harness.
Formatting caught the syntax error, but a shell sequence without fail-fast
handling continued to push and dispatch run 46886624284. That run was cancelled.
Removed the marker, reran parse/component/native checks, and changed the command
sequence to stop on any failing check before committing or dispatching.
