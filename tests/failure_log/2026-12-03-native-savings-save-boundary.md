- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` — a failed usage write removes the stale estimate until a later write succeeds
- kind: change detector
- PR: #2014

Flushing the last pending request correctly attempts a save before turn completion,
so the failed-save fixture saw three attempts instead of exactly two. Replace the
internal count assertion with an attempted write, unchanged saved snapshot bytes,
and the completed request's persisted output tokens after recovery. Keep the checks
that failed writes cannot price or publish stale totals and recovery restores savings.
