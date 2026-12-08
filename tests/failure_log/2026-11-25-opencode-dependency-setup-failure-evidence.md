- date: 2026-11-25
- test: OpenCode dependency setup failure evidence
- kind: test bug
- PR: #1830

A synthetic npm failure recorded only `failed` and hid its error code from every worker. The one install now records its exit status and allowlisted npm code without raw stderr; another worker reads that result without rerunning npm. The existing deadline and no-retry policy are unchanged.
