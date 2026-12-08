- date: 2026-11-23
- test: `tests/test_e2e.py::TestClaudeLaunch::test_launch_claude_per_model[opus-system.ai.claude-opus-5-5]`
- kind: test bug
- PR: #1844

The greeting probe inherited repository instructions; it now runs in its temporary directory. A pinned-CLI loopback capture serialized the user message as 56,660 bytes from the current checkout versus 683 bytes from an isolated directory. Historical logs show provider safeguard refusals; the exact triggering text is unproven. #1830 adds a cwd-isolation regression.
