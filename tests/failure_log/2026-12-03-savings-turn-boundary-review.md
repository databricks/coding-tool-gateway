- date: 2026-12-03
- test: `tests/native_claude/mod_tests/savings.test.ts` — `ordinary tool-loop steps save and price only at the turn boundary`
- kind: caught regression
- PR: #2014

The native Claude 2.1.325 component check observed a second usage save after the
first ordinary model step, before its turn completed. Saving whenever pending
requests reached zero also launched a pricer for each tool-loop step. Track whether
a turn completed with requests still pending, and flush their completion only in
that case. Ordinary turns save and price once at their boundary; the existing late
background-completion checks retain the no-extra-prompt requirement.
