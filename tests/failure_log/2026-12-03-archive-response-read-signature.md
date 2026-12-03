- date: 2026-12-03
- test: `tests/test_integration_runner.py::test_antigravity_download_recovers_from_transport_failure`
- kind: change detector
- PR: https://github.com/databricks/unity-gateway/pull/2069

The three interrupted-body cases initially failed with TypeError because their BytesIO
subclass accepted only read(), while the shared streaming downloader calls read(size).
The response double now accepts the normal optional size argument. Recovery, attempt
counts, installed binary contents and archive cleanup assertions remain intact.
