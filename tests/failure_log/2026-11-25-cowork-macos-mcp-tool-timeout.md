- date: 2026-11-25
- test: Cowork macOS MCP tool timeout
- kind: pending investigation
- PR: #1830

Job 139255513512, artifact 15031206265: the approved `web_search` tool returned a 180-second timeout at 14:11:02 UTC. A same-policy macOS job 139026402209 succeeded while its VM was still downloading, so VM readiness is not a universal prerequisite. One of three untimestamped backend logs contains connection errors, but its session is unknown. Generated proxy-session/request IDs and timestamped transport events now distinguish those connections without logging credentials or request contents.
