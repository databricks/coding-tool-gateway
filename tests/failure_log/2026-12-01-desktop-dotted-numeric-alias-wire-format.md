- date: 2026-12-01
- test: Desktop alias wire format
- kind: change detector
- PR: #1958

Replaced proposed v2/checksum IDs with reserved prefix plus dotted numeric UTF-8 components. Updated independent wire vectors and malformed-payload cases; legacy hash aliases and model identity assertions remain.
