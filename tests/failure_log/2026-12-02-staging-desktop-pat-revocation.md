- date: 2026-12-02
- test: `cowork-inference-staging` Desktop PAT revocation
- kind: test bug
- PR: #2026

Transient workspace errors interrupted PAT cleanup and bearer-token acquisition. Bounded
retries cover transient revocation and OAuth failures without retrying PAT creation.
