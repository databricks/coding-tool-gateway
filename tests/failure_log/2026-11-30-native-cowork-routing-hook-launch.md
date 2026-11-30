- date: 2026-11-30
- test: Native Cowork routing hook launch
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Run 46510945114 exposed Windows command quoting consumed by Cowork's Bash hook shell. Routing and connector hooks now use explicit Bash quoting with normalized executable paths; parser regressions cover both.
