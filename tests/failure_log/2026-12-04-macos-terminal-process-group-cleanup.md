- date: 2026-12-04
- test: `tests/test_macos_cowork_harness.py::test_terminal_denied_signal_requires_no_live_group_members`
- kind: test bug
- PR: #2077

The PR reference identifies the original failing run. Cowork inference completed
in run 47266987331, job 144820332732, but the Terminal
wrapper failed cleanup with `Operation not permitted`. Its old diagnostic did not
identify the syscall or process-group members, so the original permission cause
remains unproven. After a denied group signal, cleanup now checks for live members
with bounded `ps` inspection: absent/zombie-only groups need no further signal;
live groups or failed/malformed inspection still fail. Probe failure statuses and
credential removal remain intact. Native macOS verification remains outstanding.
