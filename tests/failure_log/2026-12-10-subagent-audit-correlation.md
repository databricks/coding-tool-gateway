- date: 2026-12-10
- test: `tests/test_claude_routing.py::test_concurrent_starts_without_unique_identity_leave_decisions_unmatched`, `test_subagent_start_correlates_exact_tool_id_before_model`, `test_unknown_tool_id_does_not_claim_another_pending_decision`
- kind: caught regression
- PR: pending

Concurrent subagents can start in a different order from their routing decisions.
When the start event omitted its model, audit correlation used the first pending
decision and attributed the wrong model to the child. Identical models and an
explicit unknown tool-call ID also claimed unrelated decisions. All seven
regression cases failed before the fix.

Use a unique tool-call ID match when supplied, otherwise a unique model match
or the sole pending decision. Leave ambiguous events unmatched. Routing policy
and the reported model are unchanged.
