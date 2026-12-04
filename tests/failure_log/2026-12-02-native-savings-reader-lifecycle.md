- date: 2026-12-02
- test: `tests/native_claude/mod_tests/savings.test.ts`
- kind: caught regression
- PR: #2014

Native savings fixtures showed that stopped readers and resumed sessions could keep the
full banner hidden. Renew and expire reader receipts, bind them to each session activation,
and suppress the compact amount while requests are pending.
