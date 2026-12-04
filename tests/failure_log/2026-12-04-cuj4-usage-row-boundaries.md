- date: 2026-12-04
- test: `tests/test_cuj_evidence.py::test_cuj4_usage_preserves_multiple_numeric_age_rows`
- kind: test bug
- PR: #2084

Compacting the entire usage table joined a prior saved amount with the next numeric
age, so the age splitter consumed part of the amount. A multi-row regression failed;
related controls also exposed acceptance of missing baselines and model suffixes.
The predicate preserves physical row starts before folding wrapped fields, parses
served/baseline models separately and matches the served model exactly. Negative
submicro amounts remain accepted.
