- date: 2026-12-01
- test: Windows atomic JSON unsupported-filesystem compatibility
- kind: caught regression
- PR: #1971

Unsupported POSIX-rename capabilities (WinError50/87) retain legacy os.replace only after the source handle closes; native capability-contract tests preserve ordinary file replacement while other errors still propagate.
