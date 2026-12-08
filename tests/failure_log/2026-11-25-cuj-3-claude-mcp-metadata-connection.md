- date: 2026-11-25
- test: CUJ 3 Claude MCP metadata connection
- kind: pending investigation
- PR: #1830

Job 139326832057, artifact 15038918117: `ug mcp list` passed for both fixture servers, but Claude's `fixture_metadata` remained connecting while `fixture_reader` connected; Codex then connected to and called both. The original artifact lacks backend logs, so the failing transport phase and PR involvement are unproven. CUJ terminal artifacts now retain redacted, allowlisted backend transport events.
