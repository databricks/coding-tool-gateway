- date: 2026-12-10
- test: `tests/test_macos_cowork_harness.py::test_inference_and_file_share_owned_desktop_and_keep_independent_results`
- kind: caught regression
- PR: #2249

The probe saved the redacted phase log and deleted its private source before Terminal cleanup,
while cleanup required the private file to remain. Cleanup now verifies a private capture record
against the saved evidence digest, launch log name, and byte offset before accepting the already
captured phase. It fails closed when capture metadata is corrupt or multiple launch logs exist
without identity metadata. Terminal still removes the private directory after consuming evidence.
