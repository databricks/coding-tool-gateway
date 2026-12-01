- date: 2026-11-25
- test: `tests/test_e2e.py::TestPiLaunch::test_launch_pi_per_model[gemini-system.ai.gemini-4-carbon]`
- kind: provider response / adapter defect
- PR: #1830

Jobs 138979585957, 138484583259 and 136660344420 report `Unhandled stop reason: MALFORMED_RESPONSE`: Google defines this as a malformed provider response, and the current Pi adapter lacks an explicit mapping. Two of 544 sampled Pi jobs had this reason on Carbon; one additional sampled Carbon failure was a timeout, and the named #1833 job is outside that sample. The job logs contain no raw response or request ID, and the exact CI-installed Pi version is unverified. No retry, skip or success substitution was added.
