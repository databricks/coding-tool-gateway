- date: 2026-12-01
- test: Native macOS disabled-routing control, run 46543334943
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

the recent-menu Add folder click opened the native picker, but its Go to Folder shortcut never became visible. Select an exact matching recent-folder path when available, keeping its permission grant and strict child/file/model assertions; other folders still use the native picker. The failed task was not submitted.
