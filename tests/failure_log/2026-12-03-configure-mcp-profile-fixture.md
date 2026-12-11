- date: 2026-12-03
- test: `TestGlobalCli::test_mcp_servers_are_listed_as_the_run_signed_in`
- kind: change detector
- PR: #2002

The test lacked profile metadata after strict validation was added. Its fixture now supplies
the selected profile while retaining the MCP credential assertions.
