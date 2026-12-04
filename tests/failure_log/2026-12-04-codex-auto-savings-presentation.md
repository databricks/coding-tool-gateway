- date: 2026-12-04
- test: `tests/test_codex_metadata.py::test_auto_savings_prices_real_models_before_presentation`
- kind: caught regression
- PR: pending

Auto rewrote native model identities to its synthetic display row before savings
accounting received them. The regression failed before the source fix with an
incomplete ledger. Accounting now snapshots original events before presentation
or private-event consumption, using the collector's existing deep copy. The test
checks real baselines, GPT cache-write usage, and a priced estimate while native
startup/settings display Auto, with the accounting worker deliberately delayed.
