- date: 2026-12-08
- test: `tests/test_cowork_routing.py::test_off_survives_live_profile_edits`
- kind: caught regression
- PR: #2235

After a session turned Smart Router off, editing the active Desktop profile's model list,
display label, or provider header changed the config hash used for the session controls path.
The old off file was ignored and routing fell back to the workspace preference.

The regression failed before the fix with `assert True is False`. Controls now use the generated
plugin-config identity, while validation continues hashing the refreshed profile fields.
