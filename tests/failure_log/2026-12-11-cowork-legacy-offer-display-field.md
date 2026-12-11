- date: 2026-12-11
- test: `tests/test_cowork_routing.py::test_config_uses_profile_models_without_persisting_auth`
- kind: change detector
- PR: #2352

The assertions treated an offered profile model as a known candidate when the router
supplied no candidate evidence. They now check its display label in the offered
inventory and verify that it is not marked selected.
