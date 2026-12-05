- date: 2026-12-05
- test: `Full journeys · Antigravity · Linux`
- kind: test bug
- PR: #2145

Run 47538208956, job 145730460341 failed in the pinned setup-uv action while
fetching https://raw.githubusercontent.com/astral-sh/versions/main/v1/uv.ndjson:
`fetch failed`. No dependency setup or test ran. The evidence uploader reported
no files, and the budget gate's missing test-work timing was secondary. The
action did not expose the underlying network cause. No prompt code was reached.

Warm the pinned, checksum-verified uv toolcache once without dependency caching,
then require the normal setup invocation. This gives bootstrap one additional
opportunity without replaying tests. The final attempt, pins, checksum validation,
fork cache policy and outer deadlines stay enforced. One shared action
(`.github/actions/setup-uv`) now provides the warm-up plus required setup for every
setup-uv call site: live lanes load it from the workflow revision (`.ug-ci-trusted`)
so a tested fork ref never supplies the step definitions; ci-style jobs load it from
their root checkout; security-scan loads it from its main-revision sparse checkout.
polly-review keeps an inline pair because no repository checkout exists at its
workspace root. A workflow contract checks these bounds; native manifest-fetch
recovery has not been fault-injected locally.
