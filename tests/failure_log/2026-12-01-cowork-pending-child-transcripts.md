- date: 2026-12-01
- test: `test_native_routing_collects_only_its_own_children[False]`
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

Pending session inspection retained only the parent path, discarding child transcript paths and routing history before Windows timeout capture. Preserve the matching session's full pending result. Filesystem coverage checks both pending and completed sessions and excludes unrelated children.
