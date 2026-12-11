## Checklist before requesting review

- [ ] Comment `/ug-review` and address the comments.
- [ ] Comment `/integration-test` and address any failures. Same-repository PRs accept an optional matching 7–40-character lowercase head SHA prefix; fork PRs require the full 40-character reviewed head SHA.

## Babysit PR to get merged

Optional, for maintainers' same-repo branches only (fork PRs, non-member authors, drafts and PRs not based on `main` are ignored without any comment, because `/integration-test <sha>` runs PR code with CI secrets): add the `babysit` label and the PR babysitter works the PR toward merge-ready. Remove the label to stop it.

- Resolves merge conflicts with `main`.
- Addresses `/ug-review` comments and resolves the threads.
- Retries flaky CI and attempts fixes for real failures.
- Re-posts `/ug-review` and `/integration-test <sha>` on the latest commit.
- Escalates with `babysit:needs-human` when stuck; remove that label to let it try again with fresh attempt counters. It never approves or enqueues; approval is left to reviewers and the Approval Factory.

> **Note:** If this is your first time contributing to unity-gateway, please request a maintainer to comment for you. Only Databricks org members can comment `/integration-test`, because it runs your changes with CI secrets; ask a maintainer to run it after they review your changes. Same-repository PRs accept an optional matching 7–40-character lowercase head SHA prefix; fork PRs require the full 40-character reviewed head SHA.
