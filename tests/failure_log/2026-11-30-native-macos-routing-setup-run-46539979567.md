- date: 2026-11-30
- test: Native macOS routing setup, run 46539979567
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

the new harness subprocess returned bytes to the text-only diagnostic redactor, aborting before task launch. Enable text output; regression coverage now uses a real subprocess for stdout rather than an already-decoded fixture. Baseline native inference passed; routing remained unverified in this attempt.
