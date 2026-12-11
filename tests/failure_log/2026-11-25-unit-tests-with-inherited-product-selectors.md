- date: 2026-11-25
- test: Unit tests with inherited product selectors
- kind: test bug
- PR: #1830

An inherited `UG_SKIP_OS_SETTINGS=1` suppressed managed Codex writes in 50 local cases; the offline OAuth repro already explicitly uses its SDK backend under an inherited CLI selector. A unit-only autouse fixture now removes product selectors so each test opts in explicitly.
