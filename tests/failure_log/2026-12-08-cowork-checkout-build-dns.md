- date: 2026-12-08
- test: `Integration / Cowork desktop tasks · macOS · Databricks Hosted GPT` (Install UG checkout)
- kind: test bug
- PR: pending

[Run 47942127452](https://github.com/databricks/unity-gateway/actions/runs/47942127452/job/147058222971)
failed before any Desktop assertions. With a runtime cache hit, pip still downloaded
Hatchling into its isolated build environment; DNS resolution for
`files.pythonhosted.org` failed through all of pip's built-in retries.

Cache build-system dependency wheels with the runtime and install the current checkout
from that wheelhouse with `--no-index`. Preserve PEP 517 isolation and the locked runtime
dependencies. Invalidate older runtime caches that lack the wheelhouse. This covers
all macOS Cowork providers/capabilities using the shared installer, including staging.
Windows uses separate setup and is unchanged. Cold cache population still needs the
package registry; this change eliminates network access during a warm checkout build.
