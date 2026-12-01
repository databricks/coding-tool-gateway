- date: 2026-12-01
- test: Cowork Desktop 7 display investigation
- kind: pending investigation
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

User Desktop 7.37095.0 / embedded agent 2.1.331 selected and launched Sonnet5.5 but recorded original task label. Root display cause is unconfirmed: process-level guards were absent, but SDK session guards may differ and unstreamed responses have no rewriteable input chunks. Add native SDK notice fallback and per-child display-path receipts; do not claim Desktop7 rendering verified.
