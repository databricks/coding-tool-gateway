- date: 2026-12-02
- test: `tests/e2e_cuj/test_cuj1_explicit_models.py::TestCujManagedConfiguration::test_cuj_managed_configuration`
- kind: test bug
- PR: #1958

Desktop correctly used the live GPT catalog display names, but the expected profile reused Claude Code's static labels. Expected Desktop labels now come from the independently fetched catalog; the full ordered inventory and all other profile fields remain checked.
