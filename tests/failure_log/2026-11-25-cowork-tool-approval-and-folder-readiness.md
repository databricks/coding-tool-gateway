- date: 2026-11-25
- test: Cowork tool approval and folder readiness
- kind: test bug
- PR: #1830

Permission approval follows the observed VM-ready wait; a static ordering check preserves that sequence without a redundant boolean guard. A stale UI Automation element is re-observed within the existing deadline, while a failed write remains a single failure with no retry.
