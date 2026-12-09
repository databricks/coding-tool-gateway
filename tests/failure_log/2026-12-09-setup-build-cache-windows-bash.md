- date: 2026-12-09
- test: `tests/test_setup_build_cache.py::test_live_setup_shell_programs_parse`
- kind: test bug
- PR: #2249

Candidate CI jobs 148618270082 and 148618773749 failed because the bare
`bash -n` command selected Windows' WSL launcher. It returned exit 1 with
UTF-16 Windows Subsystem text on stdout, before parsing the setup scripts.

Select the explicit 64-bit Program Files Git/bin/bash.exe path on Windows,
using the existing platform directory helper. A missing Git Bash is an
explicit failure; never fall back to WSL. Other platforms resolve Bash to an
absolute executable path. Keep parsing every real setup script and report
both output streams on failure. Filesystem cases cover Git Bash present or
absent with WSL first on PATH; an actual parser check rejects invalid shell.
Native Windows confirmation remains for the next candidate's normal CI.
