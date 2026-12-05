- date: 2026-12-05
- test: `scripts/cowork-inference/macos/terminal.py --capability routing-off`
- kind: test bug
- PR: #2138

Run 47529627959, job 145703771635 completed routing-on and same-task off/on,
then reported `Disabled routing produced a classifier decision` for a fresh
routing-off task. Artifact `cowork-inference-macos-databricks-file` shows that
`routing-off/result.json` selected the earlier routing-on session
`ca0d215a-e661-451c-9116-c166cbc6f163`. Both tasks used the same prompt and the
older transcript had been modified after the fresh task started.

The selected transcript's matching user turns are at 14:24:40, 14:26:12 and
14:28:26, before the fresh task's 14:31:26 start. A separately captured native
session records the new prompt at 14:31:55. Check the matching user prompt's
timezone-aware native timestamp against task preparation, not just file mtime.
Missing or invalid timestamps cannot establish correlation. Shared component
regressions cover stale-session rejection and preservation of a fresh pending
task; existing native-record fixtures now include their timestamps.
