- date: 2026-12-04
- test: Windows `TestOpencodeLaunch` shards 1/4 and 2/4, run 47339558181
- kind: test bug
- PR: https://github.com/databricks/unity-gateway/pull/2089

Fork PRs have no workspace secret, so the class collects three credential-free cases
instead of the live model catalog. The recorded four-shard plan owns no collected
cases in two shards. Their reports correctly say `owned: []`, but pytest exits 5,
failing the launch step and aggregate gates. The same base commit's scheduled run
47333279985 collects 12 cases and all four shards pass; PR 2087 did not cause this.

Accept exit 5 only for a launch shard with a written, nonempty collection report,
an empty owned slice, no workspace and no keyword/marker filter. Keep all other
empty-selection failures and existing JUnit/aggregate coverage proofs. Subprocess
regressions reproduce the original failure, verify all credential-free cases remain
covered exactly once, and check that filtered, unsharded, reportless and configured-
workspace empty selections still fail. No product behavior or live task was changed.
