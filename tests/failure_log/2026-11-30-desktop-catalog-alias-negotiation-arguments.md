- date: 2026-11-30
- test: `tests/test_desktop_setup.py` catalog argument assertions
- kind: change detector
- PR: #1958

During development, Desktop requested alias version 2 while resolving its fixed inventory. Updated expected arguments and the scoped catalog test double. The final implementation uses local encoding without negotiation.
