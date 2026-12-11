- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts::off honors evidence collection=1`
- kind: test bug
- PR: #2289

The added permission-preservation assertion treated the collector's explicit environment overrides as its full environment. Native subprocesses inherit the session environment, so an absent permission override preserves the original value. The assertion now checks the effective child environment and still requires the parent settings to remain unchanged. No production change was needed.
