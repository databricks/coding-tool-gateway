- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_static_custom_aliases_survive_reconfigure`
- kind: caught regression
- PR: #1958

The Desktop encoding change removed existing static custom-service alias negotiation.
Restore workspace- and schema-advertised legacy aliases and the original raw-ID fallback.
The regression failed for both advertised-alias sources on all three simulated platforms.
Restore the original custom-service tests too; repeated local and MDM configuration must
preserve these IDs while only hosted non-Claude models receive numeric aliases.
