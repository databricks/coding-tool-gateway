---
name: pr-babysitter
description: Run one scan cycle of the PR babysitter on databricks/unity-gateway. Drives PRs carrying the `babysit` label to a merge-ready state by fixing conflicts and ug-review comments, retrying flaky CI, and requesting /ug-review and /integration-test. Use when a scheduled task says "Read and follow factory/pr-babysitter/SKILL.md".
---

# PR babysitter cycle

One invocation is one cycle in a fresh sandbox. Nothing is remembered between cycles: all state
is read from GitHub (labels, review threads, checks, and hidden `<!-- pr-babysitter:... -->`
markers in comments posted as `rohita5l`). Run as `rohita5l` (`gh auth status`).

Opt-in only: a PR is in scope when it is open, not a draft, based on `main`, and carries the
`babysit` label. Removing the label is how an author stops it. Everything else is ignored
entirely: no comments, no reruns.

Ready means reported in the daily summary only. Do not ping code owners, do not enqueue the PR
for merge, do not approve. The separate Approval Factory approves PRs that have `ready-to-approve`.

## 1. Gate

The `babysit` label is the only gate; there is no repo-level switch. The global stop is pausing
or deleting the Omnigent scheduled task that runs this skill. A PR's author (or anyone) stops it
on one PR by removing the label.

## 2. Scan

```bash
python3 factory/pr-babysitter/scan.py                  # dry-run: prints the JSON plan, changes nothing
python3 factory/pr-babysitter/scan.py --apply --daily-summary
```

Run from a checkout of `main`. Rollout is dry-run first: while the README's rollout is in the
dry-run phase, never pass `--apply`; just report the plan.

`--apply` executes only the cheap actions: the one-time acknowledgement comment, `/ug-review` and
`/integration-test` comments, `gh run rerun --failed` (plus a rerun marker comment), and
escalation (`babysit:needs-human` label plus one comment mentioning the author). It also posts the
daily summary once per UTC day (see section 5). It never pushes code.

The plan lists one action per PR:

| action | meaning | who executes |
| --- | --- | --- |
| `skip`, `wait`, `wait-human-threads`, `merge-ready` | nothing to do | nobody |
| `comment-ug-review`, `comment-integration-test`, `rerun-failed`, `escalate` | cheap action | `scan.py --apply` |
| `dispatch-fixer` (`task` = `conflict`, `review-fix`, `ci-fix`) | needs code changes | you, section 3 |

Decision order, first match wins, one action per PR per run: skip rules, merge conflict,
unresolved bot review threads, failed required checks (`test`, `e2e`), no `/ug-review` on the
head, review finished without `ready-to-approve`, no `Fork integration` status on the head,
all green. A fixer already in flight, pending checks, and pending reviews or integration runs
all mean `wait`.

## 3. Dispatch fixers

For each `dispatch-fixer` entry in the plan (`scan.py` already caps the plan at 3 fixers in
flight; never exceed it yourself):

1. Record the dispatch before launching, so the attempt counts even if the fixer dies:
   `python3 factory/pr-babysitter/scan.py mark --pr <N> --kind dispatch --task <task> --sha <head_sha>`
2. Start a child Omnigent session with `mcp__omnigent__sys_session_create`: placement
   `managed`, workspace = `databricks/unity-gateway`, prompt = the contents of
   `factory/pr-babysitter/fixer.md` with the placeholders filled in: `{{PR}}`, `{{TASK}}`,
   `{{START_SHA}}` (the plan's `head_sha`), `{{THREAD_IDS}}` (for `review-fix`; else empty),
   `{{FAILED_CHECKS}}` (for `ci-fix`; else empty).
3. Do not wait for the child. It posts a `fixer-done` marker itself when it finishes, and a
   dispatch older than 60 minutes counts as dead. The next cycle picks the PR up again from
   whatever head the PR then has.

If `--apply` was not used (dry-run), do not dispatch; list what would be dispatched.

## 4. Guardrails (apply to you and to fixers)

- The author's changes always win. Never revert or overwrite author commits. Never force-push
  over anyone. Merge `main` into the branch; never rebase.
- A fixer pushes at most once, and only if the remote head still equals the SHA it started from
  (`scan.py guard`). If the author pushed meanwhile, the fixer discards its work.
- Never push to a PR that has `ci-factory-approval` and an approval, unless it has a merge
  conflict. Pushes dismiss factory approvals. (`scan.py` already plans `wait` for those.)
- Never touch drafts, PRs without the `babysit` label, PRs labeled `babysit:needs-human`, or PRs
  whose base is not `main`.
- Caps (all derived from GitHub markers, so they survive restarts): 3 review-fix rounds per PR,
  2 flaky reruns per head SHA, 2 real-failure (ci-fix) attempts per PR, 2 conflict-fix attempts
  per PR, 3 `/ug-review` requests per head, 2 `/integration-test` requests per head, 3
  concurrent fixers. Hitting a cap escalates; do not keep looping.
- Never comment on, label, rerun, or push to a PR the plan does not list with an action.
- No Omnigent schedules or other recurring jobs are created by this skill.

## 5. Escalation and daily summary

Escalation is `scan.py --apply` adding `babysit:needs-human` plus one comment mentioning the
author with the reason. The PR stays labeled `babysit` but is skipped until a human removes
`babysit:needs-human`. Fixers escalate the same way for anything outside their remit:
`python3 factory/pr-babysitter/scan.py escalate --pr <N> --reason "<why>"`. Escalate, do not
loop, for: `src/ucode/cli.py` PRs (the reviewer fails closed and never adds the label), a
correctness or security review comment the fixer disagrees with, and any cap hit.

The daily summary is a single open issue titled `PR babysitter daily summary`; `--daily-summary`
creates it if missing and adds one comment per UTC day (idempotent via a `daily date=` marker).
It lists the count per action plus merge-ready, escalated, and waiting-on-human PRs. Tell the
user in your final message which PRs are merge-ready and which were escalated.

## 6. Final message

Report: counts per action, what `--apply` did, which fixers were dispatched
(PR, task, session), and anything escalated.
