- date: 2026-11-25
- test: Windows Codex desktop sandbox readiness
- kind: third-party app defect
- PR: #1830

Fix pending. Main job 138168430780, artifact 14884315767: the pinned app can query readiness before the app-server identity is ready and caches `checkFailed` indefinitely without retry. Job 138895741172 recorded the same error but passed after the existing visible recheck. The e2e owner is collecting timestamped logs for an ordering fix; no retry or skip was added.
