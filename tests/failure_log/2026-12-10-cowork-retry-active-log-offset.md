- date: 2026-12-10
- test: `tests/test_macos_cowork_harness.py::test_terminal_cleanup_applies_phase_offset_to_active_retry_log`
- kind: caught regression
- PR: #2249

In sample 19, native startup recovered and the skill and routing-on assertions passed, but Terminal
cleanup rejected the shared phase offset. Retry launch 2 writes to `native-attempt-2.log`; the skill
to routing-on handoff advances its offset on that active file. Terminal cleanup always sliced
`native.log`, the first launch's file. Persist the active private log basename with each offset and
have cleanup apply the unchanged bounds checks to that file. Negative and oversized offsets,
missing active files without a valid captured phase, and unsafe names remain failures. After
redacted phase evidence is saved, a private digest record binds it to the launch name, offset, and
source length before expected private-log deletion; Terminal verifies that record and still removes
the private directory. If both launch logs exist without identity metadata, cleanup fails instead
of choosing the first. No functional assertion or startup retry rule changed.
