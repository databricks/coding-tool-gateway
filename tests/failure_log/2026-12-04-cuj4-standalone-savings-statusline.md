- date: 2026-12-04
- test: `tests/test_cuj_evidence.py::test_cuj4_claude_savings_requires_numeric_native_band_or_cost_line`
- kind: test bug
- PR: #2077

The Claude UI evidence reader rejected a valid compact savings estimate on its
own status-line row because the start anchor matched only the whole footer.
Enabled multiline anchoring and added standalone savings and extra-cost cases,
including a numeric sub-cent amount. The new case reproduced the false negative
before the reader fix; existing native-band and negative controls remain intact.
