- date: 2026-12-03
- test: `Integration / Full journeys · Antigravity · Linux`
- kind: test bug
- PR: https://github.com/databricks/unity-gateway/pull/2069

Run 47195847241 failed before tests started: the Antigravity archive download raised
`IncompleteRead(64283 bytes read, 73865726 more expected)`. The installer now retries
transient transport failures at most three times using the existing classifier and
2- and 4-second backoffs. Certificate and checksum validation remain fail-closed.
Component tests cover interrupted-body recovery, connection reset, timeout, exhausted
attempts and certificate rejection; the existing swapped-archive test retains checksum coverage.
