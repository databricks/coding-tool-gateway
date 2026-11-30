- date: 2026-11-30
- test: Native Cowork routing PAT authentication
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Run 46512841257 executed the hook but routes:validate returned 401 because ensure_pat_bearer received the workspace/profile as profile/token. The hook now resolves the actual named profile PAT, covered through the real PAT environment helper.
