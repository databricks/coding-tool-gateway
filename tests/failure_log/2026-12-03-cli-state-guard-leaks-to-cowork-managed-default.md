- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_managed_routing_defaults_and_explicit_workspace_controls`
- kind: test bug
- PR: #2061

An earlier CLI test left its fixture's mocked state writer installed. The Cowork
off command then could not persist its override, so the managed default stayed
enabled. The shared-cleanup fix landed in #2003. This PR adds a serial CLI-to-Cowork
regression for that leak; existing off/default and generated-plugin assertions
remain intact.
