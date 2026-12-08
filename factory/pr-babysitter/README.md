# pr-babysitter

An opt-in factory skill that drives PRs to a merge-ready shape on `databricks/unity-gateway`:
no merge conflicts, `test` and `e2e` green, `/ug-review` run on the current head with
`ready-to-approve`, zero unresolved review threads, and a green `Fork integration` status from
`/integration-test` on the head. It then hands off: the existing Approval Factory approves PRs
that carry `ready-to-approve`. The babysitter does not ping code owners or enqueue merges.

Opt in by adding the `babysit` label to a (non-draft, base `main`) PR; remove it to stop.
`babysit:needs-human` is added when the babysitter escalates and pauses it on that PR.

This directory is not packaged: the wheel contains only `src/ucode` and `skills/`.

## Files

- `SKILL.md`: the cycle the scheduled agent follows.
- `scan.py`: GraphQL scan plus pure decision logic, `--apply` for cheap actions, and the helper
  subcommands `mark`, `guard`, and `escalate`. Tests: `tests/test_pr_babysitter_scan.py`.
- `fixer.md`: prompt template for a child fixer session.

## Design notes

- State lives in GitHub only. Counters are hidden markers
  (`<!-- pr-babysitter:<kind> key=value -->`) in comments posted by `rohita5l`: `ack` (the
  one-time pickup comment), `dispatch kind=<task> sha=<head>` (fixer attempts and in-flight
  detection), `fixer-done`, `rerun sha=<head>`, `escalated`, `daily date=`. `/ug-review` and
  `/integration-test` requests are counted from the comments themselves, since those commands
  must be exact; a request counts when posted after the head commit's commit time.
- Gate: only PRs with the `babysit` label are read at all. There is no repo-level kill switch;
  to stop everything, pause or delete the Omnigent scheduled task.
- Caps: 3 review-fix rounds per PR, 2 flaky reruns per head SHA, 2 ci-fix attempts per PR, 2
  conflict-fix attempts per PR, 3 concurrent fixers.
- Flake versus real failure: a required check that is also red on the last 5 `main` commits, or
  whose failed-job log shows runner, network, or setup errors, is retried with
  `gh run rerun --failed`. CI already skips quarantined tests (docs/flaky-test-quarantine.md),
  so a quarantined test does not fail the check and needs no separate handling.
- Pending required checks do not delay `/ug-review` or `/integration-test`; only the final
  "ready" verdict waits for them.

## Omnigent schedule (create it by hand after this merges; this PR does not)

| field | value |
| --- | --- |
| agent | codex-native |
| permission_mode | full-access |
| rrule | `FREQ=MINUTELY;INTERVAL=15` |
| execution_target | `managed_sandbox` |
| overlap | skip |
| cost cap | none |
| prompt | `Read and follow factory/pr-babysitter/SKILL.md on databricks/unity-gateway` |

Point it at `main`, so the skill is only live once this directory is merged.

## Rollout

1. Make sure the labels `babysit` and `babysit:needs-human` exist.
2. Dry-run: schedule with the skill told not to pass `--apply` (or run
   `python3 factory/pr-babysitter/scan.py` by hand) and check the JSON plan on a few labeled PRs.
   `--label <other-label>` (simulates opt-in for PRs with that label) exists for read-only
   exploration and is refused with `--apply`.
3. Apply: switch the cycle to `scan.py --apply --daily-summary` once the plans look right.

To stop everything immediately, pause or delete the Omnigent scheduled task.
