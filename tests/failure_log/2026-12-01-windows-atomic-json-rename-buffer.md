- date: 2026-12-01
- test: Windows atomic JSON rename buffer
- kind: caught regression
- PR: #1971

Job 142421286348 exposed WinError123 because the Win32 filename translator requires a terminating WCHAR; the buffer now includes it without counting it in FileNameLength. Native contracts assert x64 field offsets, structure bounds, normalized absolute paths, and the terminator.
