- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` / `off then on restores the banner when the compact reader has stopped`
- kind: caught regression
- PR: #2014

Stopping estimate refresh retained the previous compact-reader state. After OFF/ON
with the reader gone, a new estimate could remain hidden until the next timer tick.
Reset the compact state when refresh stops so the full fallback appears immediately.
The regression failed on 6c118890 with no visible estimate after the new turn.
