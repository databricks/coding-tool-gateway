- date: 2026-12-04
- test: `tests/test_claude_mod.py::test_mod_auto_flag_is_derived_only_from_version`
- kind: change detector
- PR: #2077

Linux shard 3 and Windows shard 34 still expected Auto to be disabled for the
new shared `subagent_auto_savings_v0` version. The intended preset enables Auto
for both agents. Added that version to the explicit expected eligible versions;
unknown selectors, inherited-flag rejection and input preservation remain checked.
Reproduced locally before updating the expectation with retries disabled.
