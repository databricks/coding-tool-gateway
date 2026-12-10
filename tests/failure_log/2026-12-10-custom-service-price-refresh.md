- date: 2026-12-10
- test: `tests/test_codex_savings.py::test_custom_service_lookup_failure_preserves_verified_price_until_expiry`
- kind: caught regression
- PR: #2247

A failed or timed-out metadata lookup removed a custom service's valid cached price,
hiding a working savings estimate. Failed lookups now retain only previously verified,
unexpired prices with their original expiry. Successful lookups that find external or
mixed destinations still remove the old price, as do failed lookups with unverified prices.
