- date: 2026-12-01
- test: `tests/e2e_mdm_windows/run.ps1` timeout and profile cleanup
- kind: test bug
- PR: #1713

Run 43975079900 started the five-second timeout before the grandchild PID receipt existed. The self-test now waits for readiness within a separate 60-second bound; run 46701128790 passed the timeout and descendant checks. That run still retained the profile with no remaining user process. USER workers now use profiled process logon instead of Task Scheduler's password logon, retaining the profile-unloaded assertion. Run 46724021022 passed both agents' real inference and profile unload.
