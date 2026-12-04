- date: 2026-12-04
- test: `tests/e2e_cuj/test_cuj2_mps_mcp.py::TestCuj2CopilotInference::test_cuj_copilot_inference`
- kind: test bug
- PR: pending

[CI job](https://github.com/databricks/unity-gateway/actions/runs/47416624695/job/145334219908)
at `7e554787c313cd44b7d71883e2f1bc8c44b8f68e` failed both attempts after Copilot
1.0.91 successfully read the hidden file and answered on the expected Haiku model.
Each recorded exchange contained HTTP 400, then HTTP 200 with tool use, then HTTP 200
with the final answer. The test incorrectly required HTTP 200 from every attempt.

A local protocol probe of the pinned Copilot binary confirms its native retry removes
only `thinking.block_binding` after a `thinking.adaptive.block_binding: Extra inputs
are not permitted` validation error; an unrelated error does not trigger that recovery.
The shared evidence helper now recognizes only this specific error and exact payload
change, and still requires the retry's nonempty HTTP 200. The CUJ retains its completed
file task, native-model and per-request provider/model checks. Negative component cases
reject unrelated errors, missing/failed retries, and other payload changes.

The CI artifact omits the raw error message and retried payload; the precise validation
wording and payload delta in that live run cannot be independently rechecked from it.
Fresh live validation requires the CUJ service-principal credentials, unavailable locally.
