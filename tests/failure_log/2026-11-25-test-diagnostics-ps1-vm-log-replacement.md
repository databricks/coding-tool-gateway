- date: 2026-11-25
- test: `scripts/cowork-inference/test-diagnostics.ps1` VM log replacement
- kind: test bug
- PR: #1830

Polly reproduced a replaced log growing past the saved byte offset while its completion marker was before that offset. Comparing the saved prefix hash detects changed prefixes before scanning, including longer replacements.
