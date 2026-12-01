- date: 2026-11-25
- test: Cowork Windows MCP task timeout
- kind: pending investigation
- PR: #1830

Job 139154078367 (artifact 15015373380) approved the MCP tool at 11:04:17 UTC before VM startup finished at 11:05:18; whether that ordering caused the 300-second timeout is unproven. Each submitted task now waits for a fresh VM startup or reconnect before permitting a tool, within the existing task deadline. Pending matching transcripts and available MCP backend logs are retained for diagnosis; native validation and the timeout's cause remain outstanding.
