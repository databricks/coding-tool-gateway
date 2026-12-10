- date: 2026-12-10
- test: `tests/test_claude_windows_smart_routing.py::test_windows_subagent_routing_uses_native_binary_without_unix_imports`
- kind: change detector
- PR: #2267

Native plugin packaging reached pathlib while the Windows launch test had changed
the process-wide OS name, causing a Linux WindowsPath crash before assertions.
Simulate Windows only in the launch module and retain the host filesystem. Verify
the additional native ug plugin and its cleanup alongside the routing plugin and
caller plugin; retain the native executable and Unix-import rejection checks.
