- date: 2026-12-03
- test: `tests/test_cowork_routing.py::test_validation_eviction_preserves_explicit_session_controls`
- kind: caught regression
- PR: #1998

Verdict pruning also matched task control files, so newer validated tasks could erase an
open task's explicit off setting. Its next status check restored the enabled workspace
default. Pruning now excludes controls; workspace cleanup still removes them explicitly.
The regression uses a two-verdict limit, verifies eviction of the old verdict while both
on and off controls survive, and checks subsequent status and child-routing behavior.
