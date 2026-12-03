- date: 2026-12-03
- test: `tests/test_desktop_setup.py::test_provider_model_metadata_is_preserved`
- kind: caught regression
- PR: #1958

Canonicalizing every display-name key merged distinct provider labels and changed duplicate
label fallback. GPT context inference also added prefer1m to existing raw and legacy provider
IDs. Restore the original label path and restrict the preference to new numeric hosted GPT
aliases. The regression failed with unique and duplicate labels on all simulated platforms.
