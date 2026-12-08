- date: 2026-12-03
- test: `Integration / Cowork desktop tasks · Windows · Databricks Hosted` (Assert Cowork Smart Routing on then off)
- kind: test bug
- PR: #2047

Run 47085069670 on main failed with "Parent did not return the hidden file value" although the parent answered "The subagent read the file and confirmed its contents. Here is the value verbatim:\n\nrouting-proof-d3becda1b0ed". The same commit passed in five other main runs. Run 47133593463 failed with "Parent used Read on the delegated file". Both failures came from model-behavior assertions: exact reply text, and which agent chose to Read `input.txt`. The routing evidence parser no longer checks reply text or file reads. Instead, it fails when a parent or completed-child transcript turn is a Claude Code API error (`isApiErrorMessage`, `apiErrorStatus`, or a synthetic "API Error" reply), and it requires a finished, non-empty reply from a real model. The structural routing checks are unchanged. Replaying both runs' artifacts through the new parser passes.
