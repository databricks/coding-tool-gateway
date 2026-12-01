- date: 2026-12-01
- test: Cowork native notice fallback
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

fallback and display receipts depended on a completed spawn callback. Emit from successful tool-call completion and retain safe display-path traces through the local router helper, independently of plugin-cache writes. Component cases cover missing spawn callbacks and unwritable caches; the user Desktop 7 root cause remains unconfirmed.
