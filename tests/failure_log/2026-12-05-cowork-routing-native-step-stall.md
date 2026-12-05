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

Diagnostics only: retain correlated native stream entry, first chunk, completion
or error and spawn-return events in native local event files, collected as `session.lifecycle` in result artifacts.
The shared module covers both Desktop platforms and routed model variants.
Routing-off and parent steps emit no lifecycle events. Assertions, deadlines, retries, model choices
and assignments are unchanged. Native-host failure/privacy checks, a controlled
native Messages journey and pending-artifact checks validate capture; a fresh
Windows/Desktop run is still required. This does not establish a flake repair.
