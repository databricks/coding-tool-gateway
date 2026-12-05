- date: 2026-12-05
- test: `scripts/cowork-inference/test-task.ps1 -Capability routing`
- kind: pending investigation
- PR: #2125

Scheduled run 47466790883, attempt 1, job 145505561794 tested
`e42e1dbdf530fd5f099a5f36fd55d84bf67b7072`. Routing-on timed out after 300 seconds.
Two routed children read the hidden file and completed. The Sonnet parent treated
the opaque file value as routing metadata and launched a third child, whose native
transcript contains only its prompt and attachments. The UI was still running;
there is no evidence attributing the stall to request dispatch, provider latency,
or a native scheduling problem.

Diagnostics only: the CI harness creates and installs a separate native observer
plugin before routing-on. Its child lifecycle metadata goes directly to disposable
CI artifacts and is correlated using native session/child/tool/turn IDs. Product
code, generated UG configuration and product retention remain unchanged. The
observer also sees children while routing is off; task assertions do not consume
its output. Native-host controlled failures/privacy and installer tests cover the
harness. Native request dispatch remains outside the available hook boundary;
this does not establish a flake repair.
