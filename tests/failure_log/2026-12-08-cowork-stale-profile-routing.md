- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_hook_refreshes_active_profile_models_and_source`
- kind: caught regression
- PR: [#2235](https://github.com/databricks/unity-gateway/pull/2235)

The hook validated the active Desktop profile but still routed from the model list
captured when the plugin was configured. Adding GLM to the profile made the router
select an unoffered model, and removing it left stale inventory and provider headers.
The regression failed before the fix with `KeyError: 'model'`.

The hook now refreshes profile models, display names and provider headers after
workspace/selection validation and before routing. The changed profile becomes part
of the session-validation cache key, so Cowork revalidates the changed inventory
and provider source while retaining the configured router and policy snapshots.
