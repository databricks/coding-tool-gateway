- date: 2026-11-30
- test: `test_hook_cli_preserves_utf8_assignment_on_windows`
- kind: caught regression
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Desktop hooks decoded UTF-8 JSON using Windows locale, corrupting assignments or discarding valid payloads. Read JSON bytes before decoding; verified prompt, classifier request and decision digest preserve Unicode.
