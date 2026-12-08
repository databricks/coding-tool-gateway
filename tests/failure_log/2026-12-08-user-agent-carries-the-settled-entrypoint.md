- date: 2026-12-08
- test: `tests/native_claude/test_mod.py::test_user_agent_carries_the_settled_entrypoint`
- kind: test bug
- PR: #2210

Every case failed in CI with `bwrap: Can't mkdir /etc/claude-code: Permission denied`: the runner
has no `/etc/claude-code`, and an unprivileged sandbox that binds the host's `/` can't create that
mount point. The sandbox now rebuilds `/etc` on a tmpfs from the host's entries (minus any
`claude-code`) before binding the fixture policy, and the skip probe runs that same sandbox.
