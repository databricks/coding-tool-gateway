- date: 2026-12-02
- test: Managed config · Codex · Smart routing · Build and validate observed model ledger
- kind: test bug
- PR: #2007

Runs 46841101805 (job 143321695933), 46850151333 (job 143352524383), 46890325783 (job
143492431177) and 46912784748 (job 143572517763) passed every selected test, then failed the
lane check with `Model ledger contains unmapped case evidence`. In each artifact the only
unmapped rows came from `test_smart_router_skill_turns_codex_subagent_routing_back_on`, where
Codex recorded `turn_context.model` as its native catalog slug `gpt-6.1-sol`. The ledger mapped
names to fixture services only by stripping `system.ai.`, so it could not match
`system.ai.gpt-6-1-sol`; the lane failed whenever the router picked that model. The ledger now
also matches a unique service after normalizing dots to hyphens, and the lane error names the
unmapped cases.
