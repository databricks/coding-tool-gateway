- date: 2026-12-10
- test: `tests/test_macos_cowork_harness.py::test_terminal_cleanup_applies_phase_offset_to_active_retry_log`
- kind: test bug
- PR: #2249

The Windows unit shard failed because the test compared raw evidence bytes against LF bytes,
although `Path.write_text` correctly uses the platform newline. The retry-log inputs and byte
offset remain explicit `write_bytes` fixtures; compare the decoded evidence text so Windows CRLF
and POSIX LF both verify the same selected suffix. No production behavior changed.
