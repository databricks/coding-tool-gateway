- date: 2026-12-11
- test: `tests/native_claude/mod_tests/register.test.ts` — resumed off hands off before returning without waiting for target inspection
- kind: caught regression
- PR: #2289

A resumed session returned from `/smart-router off` before either capture handoff
when optional target inspection stalled. Exiting then could lose the observation.
Dispatch both stages without that lookup; Isaac already selects the prior task
from the captured transcript. Native Claude 2.1.325 reproduced the missing handoffs.
