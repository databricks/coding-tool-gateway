- date: 2026-11-25
- test: Smart Router validation timing and error attribution
- kind: caught regression
- PR: #1830

Polly found that timing text was embedded in the error reason before metrics and then parsed back out, and that urllib error responses lost request IDs. The check now returns diagnostics separately with the original reason last for metrics; a real urllib HTTP 500 regression verifies the response ID survives.
