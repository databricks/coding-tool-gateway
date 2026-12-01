- date: 2026-12-02
- test: `tests/test_cowork_session_evidence.py` routed child completion and disabled-role checks
- kind: test bug
- PR: [#1957](https://github.com/databricks/unity-gateway/pull/1957)

The evidence parser accepted a correct parent answer even when the child returned an incorrect answer or the parent used Read on input.txt. Disabled routing rejected only obsolete per-model roles. Require the same routed child to Read the file successfully and return its exact contents, reject a parent Read, and reject UG roles in either the call or native receipt while off. Offline replay confirmed those three cases passed the old parser and fail the corrected parser; extra planning children remain allowed. No new live Desktop run is established by these parser checks.
