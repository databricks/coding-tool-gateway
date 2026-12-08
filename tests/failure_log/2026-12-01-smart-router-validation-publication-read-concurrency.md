- date: 2026-12-01
- test: Smart Router validation publication/read concurrency
- kind: caught regression
- PR: #1971

Windows readers share delete access and the writer uses POSIX-semantics atomic rename; ordinary MoveFileEx still failed both held-open regressions in job 142415417215. Concurrent control/result reads retain the old snapshot while the new verdict is published.
