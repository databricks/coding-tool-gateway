- date: 2026-12-01
- test: Cowork MCP web search connector attachment
- kind: test bug
- PR: #1981

Desktop could create the task session before the managed connector finished connecting; both platform harnesses now wait for the current launch's connector before creating the task. A parked connect failure does not end the wait because Desktop retries it lazily; the deadline error carries the last failure, and proxy logs are reported with redacted upload-visible names.
