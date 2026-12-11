- date: 2026-12-02
- test: `tests/test_codex_savings.py::test_launch_reuses_shared_prices_only_for_opted_in_terminal`
- kind: caught regression
- PR: #1989

Codex price refresh recognized GPT aliases and full service names but omitted other
`databricks-` model aliases. A routed response using one of those aliases had no cached
price and suppressed the estimate.

`test_launch_reuses_shared_prices_only_for_opted_in_terminal` now checks a non-GPT alias
alongside a full custom service name. The test failed before sharing service-name
normalization with the Claude savings price refresh.
