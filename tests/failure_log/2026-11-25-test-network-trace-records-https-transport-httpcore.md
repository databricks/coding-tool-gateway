- date: 2026-11-25
- test: `tests/test_route_validation.py::test_network_trace_records_https_transport[httpcore]`
- kind: test bug
- PR: #1830

A subprocess inherited the developer's saved Python TLS-store choice and selected urllib instead of pooled HTTP. The subprocess now uses an isolated home and removes the inherited selector; the transport assertions and timeouts are unchanged.
