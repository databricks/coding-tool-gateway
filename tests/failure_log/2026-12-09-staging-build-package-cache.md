- date: 2026-12-09
- test: Windows staging Claude and Copilot checkout wheel setup
- kind: pending investigation
- PR: [#2249](https://github.com/databricks/unity-gateway/pull/2249)

Main run 48260266555 jobs 148152207420, 148152207424 and 148152207291
failed before tests while fetching hatchling or uv-dynamic-versioning from
the approved internal index. Two HTTP retries already occurred. The transport
cause remains unresolved; a cold-cache request can still fail.

The shared live action now builds the checkout wheel before live setup and saves
only dependency download-cache directories after a successful trusted scheduled
main build. Cache keys isolate OS, architecture, actual Python version, uv pin,
build inputs and selected index. Restore uses an exact key without fallbacks.
Private or credentialed index URLs do not select this shared cache. PRs and
explicit alternate refs cannot publish it. Home, state, virtualenvs, built ug
wheels, source-build/git caches and agent/test-mutated data are not saved.

`run_integration.py --build-cache PATH` changes only the checkout wheel-build
subprocess environment. Agent/runtime/test caches retain their fresh default.
`--build-wheel-only` runs without credentials, agent tools or live tests and
writes normal versions.json evidence. The caller passes the newly produced
wheel with `--ug-wheel` and `--ug-wheel-manifest`; digest, current commit and
tracked source diff must match before installation. Release-version selection
and ordinary supplied-wheel runs keep their existing behavior.

Component checks exercise environment separation, fatal build failures,
provenance/tamper rejection, cache-key boundaries and shell syntax. A local
real checkout build through the approved proxy populated the selected cache;
copying only the saved download directories to a new path supported an offline
checkout wheel build. This proves local reuse, not native Windows runner-cache
restore, remote reliability or a repair to cold network connectivity.
The separate setup-uv manifest retry is owned by existing open [PR 2196](https://github.com/databricks/unity-gateway/pull/2196);
this change does not duplicate it or retry any test.
