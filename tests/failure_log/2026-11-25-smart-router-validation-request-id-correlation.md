- date: 2026-11-25
- test: Smart Router validation request-ID correlation
- kind: test bug
- PR: #1830

Polly identified duplicate sanitizers with different selection orders: when multiple request-ID headers were present, the product trace could record a different ID than the forwarding recorder. Both now apply matching header priority and strict ASCII validation; a regression compares their results while preserving the integration suite's black-box boundary.
