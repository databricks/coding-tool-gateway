- date: 2026-12-09
- test: `tests/test_vm_lifecycle_observer.py::test_real_stdout_text_capture_redaction_bounds_and_raw_deletion`
- kind: test bug
- PR: research branch only

Generated sampler fixture referenced parent Python variable from child process. Replaced reference with literal executable path so real subprocess stdout tests exercise observer decoding, redaction and byte bounds.
