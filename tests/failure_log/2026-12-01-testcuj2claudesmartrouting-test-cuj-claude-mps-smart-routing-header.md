- date: 2026-12-01
- test: `TestCuj2ClaudeSmartRouting::test_cuj_claude_mps_smart_routing_header`
- kind: test bug
- PR: #850

A Haiku session-title request repeated the task marker and was mistaken for routed inference. Reuse exact task and tool matching, preserving provider/model, HTTP 200, native completion and retry checks.
