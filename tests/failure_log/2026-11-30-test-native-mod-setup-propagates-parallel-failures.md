- date: 2026-11-30
- test: `tests/test_integration_contract.py::test_native_mod_setup_propagates_parallel_failures`
- kind: test bug
- PR: #1809

Windows jobs 142203758431, 142203758459, 142203758460 and 142203758499 failed because `/bin/bash` does not exist on Windows. Resolve Bash from PATH as the existing CI budget tests do, preserve the Windows environment, and capture command output without a platform-specific file path.
