- date: 2026-12-10
- test: `tests/test_cli.py::TestLaunchGatewayProbeOptOut`, `TestExplicitConfigureGatewayVerification`
- kind: test bug
- PR: #2291

Initial opt-out tests used an unresolved provider service to suppress discovery,
which failed during provider resolution. The tests now supply a static managed
model configuration. The global configure case also needs its published-config
input isolated and a synthetic CLI token available to its authentication module.
The initial fixture referenced a function-local import through the CLI module;
patching the owning published-config module fixes that setup error.
