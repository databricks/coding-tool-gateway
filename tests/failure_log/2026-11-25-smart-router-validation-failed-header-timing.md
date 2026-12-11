- date: 2026-11-25
- test: Smart Router validation failed-header timing
- kind: caught regression
- PR: #1830

Polly identified that the diagnostic labeled a failed response-header wait as `headers-complete`; failure and completion now have distinct source labels, covered by a regression.
