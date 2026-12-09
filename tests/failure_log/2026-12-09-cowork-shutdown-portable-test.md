- date: 2026-12-09
- test: `tests/test_macos_cowork_harness.py::test_desktop_shutdown_reaps_graceful_and_stuck_apps`
- kind: test bug
- PR: #2249

The new macOS shutdown regression ran on Windows and accessed signal.SIGKILL, which
Python does not expose there. The fake app models a native macOS process exit status;
use its explicit -9 status without consulting the host's signal module. Both graceful
exit and forced reap cases continue running on Windows and POSIX. No application
behavior or native CI assertion changes.
