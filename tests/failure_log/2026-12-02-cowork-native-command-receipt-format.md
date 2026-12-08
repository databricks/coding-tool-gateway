- date: 2026-12-02
- test: macOS Cowork on/off/on session journey, run 46886892130
- kind: test bug
- PR: #1998

With real keystrokes, Desktop dispatched `/ug:smart-router off` and displayed
`ug: Smart Router is off` without inference. The harness incorrectly expected
SDK audit `local_command_run` records in a persisted project transcript. Project
transcripts instead store a system `local_command` row with `commandRun` and stdout
content. Parse both native formats, requiring exact command/arguments and either
synthetic audit output or native stdout. Echoes, real model answers and stderr do
not establish command execution; completed follow-up inference is still required.
