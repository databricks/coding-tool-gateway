#!/usr/bin/env python3
"""Scan opted-in PRs (label `babysit`) and plan the next pr-babysitter action for each.

Read-only by default (dry-run). `--apply` executes the cheap actions only (comments, reruns,
labels). Fixer dispatch is left to the agent; see SKILL.md.

All state is derived from GitHub: labels, review threads, check runs, and hidden markers in
comments the babysitter itself posted (`<!-- pr-babysitter:<kind> key=value ... -->`).

The decision logic (`decide`, `classify_failure`, `parse_markers`, `fixer_may_push`) is pure and
unit-tested; everything that talks to `gh` lives in the I/O section at the bottom.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

DEFAULT_REPO = "databricks/unity-gateway"
SUMMARY_ISSUE_TITLE = "PR babysitter daily summary"

BOT_LOGIN = "github-actions"
REQUIRED_CHECKS = ("test", "e2e")
FORK_INTEGRATION_CONTEXT = "Fork integration"

LABEL_OPT_IN = "babysit"
LABEL_NEEDS_HUMAN = "babysit:needs-human"
LABEL_READY = "ready-to-approve"
LABEL_FACTORY_APPROVAL = "ci-factory-approval"

ACK_MARKER = "<!-- pr-babysitter:ack -->"
MARKER_RE = re.compile(r"<!--\s*pr-babysitter:([a-z-]+)((?:\s+[\w-]+=[^\s>]*)*)\s*-->")


@dataclass(frozen=True)
class Caps:
    review_fix_rounds: int = 3  # per PR
    flaky_reruns_per_sha: int = 2
    ci_fix_attempts: int = 2  # per PR
    conflict_fix_attempts: int = 2  # per PR
    review_requests_per_sha: int = 3  # `/ug-review` comments on one head
    integration_requests_per_sha: int = 2  # `/integration-test` comments on one head
    max_concurrent_fixers: int = 3
    fixer_ttl: timedelta = timedelta(minutes=60)  # in-flight window of a dispatched fixer
    review_pending: timedelta = timedelta(minutes=45)  # ug-review job timeout is 30 min
    integration_pending: timedelta = timedelta(minutes=45)  # fork integration takes 11-24 min
    label_lag: timedelta = timedelta(minutes=10)  # bot review -> label
    settle: timedelta = timedelta(minutes=5)  # head must be quiet before /integration-test


DEFAULT_CAPS = Caps()


# --------------------------------------------------------------------------------------------
# Pure logic
# --------------------------------------------------------------------------------------------


def parse_markers(comments: list[dict], trusted: set[str]) -> list[dict]:
    """Return markers posted by trusted logins as {kind, attrs, at}, oldest first."""
    found = []
    for comment in comments:
        if comment.get("author") not in trusted:
            continue
        for match in MARKER_RE.finditer(comment.get("body") or ""):
            attrs = dict(pair.split("=", 1) for pair in match.group(2).split())
            found.append({"kind": match.group(1), "attrs": attrs, "at": comment["at"]})
    return sorted(found, key=lambda m: m["at"])


def marker(marker_kind: str, /, **attrs: object) -> str:
    body = "".join(f" {key}={value}" for key, value in attrs.items())
    return f"<!-- pr-babysitter:{marker_kind}{body} -->"


def fixer_may_push(start_sha: str, remote_head_sha: str) -> bool:
    """Author wins: a fixer may push only if the PR head is still the commit it started from."""
    return bool(start_sha) and start_sha == remote_head_sha


_INFRA_PATTERNS = re.compile(
    r"(The runner has received a shutdown signal|runner .* lost communication|"
    r"The operation was canceled|No space left on device|Temporary failure in name resolution|"
    r"Could not resolve host|Connection (reset|refused|timed out)|ConnectionResetError|"
    r"ReadTimeout|ConnectTimeout|TLS handshake timeout|HTTP (50[0234])|"
    r"\b50[234] (Server|Bad Gateway|Service)|rate limit exceeded|"
    r"Failed to (download|fetch)|Unable to (download|resolve)|npm ERR! network|"
    r"Error: The process '.*' failed with exit code 128|Set up job.*failed|"
    r"Download the quarantine list.*failed)",
    re.IGNORECASE,
)


def classify_failure(check: str, log_text: str, main_failing: set[str]) -> str:
    """Return "flake" for infra/known-flaky failures, else "real".

    CI itself skips quarantined tests, so a quarantined test never fails the check; the signals
    here are a check that is also red on recent main, and runner/network/setup errors in the
    failed-job log.
    """
    if check in main_failing:
        return "flake"
    if _INFRA_PATTERNS.search(log_text or ""):
        return "flake"
    return "real"


def _count(markers: list[dict], marker_kind: str, **attrs: str) -> int:
    return sum(
        1
        for item in markers
        if item["kind"] == marker_kind and all(item["attrs"].get(k) == v for k, v in attrs.items())
    )


def _since(comments: list[dict], body: str, since: datetime) -> list[dict]:
    return [c for c in comments if (c["body"] or "").strip() == body and c["at"] >= since]


def inflight_fixer(markers: list[dict], head_sha: str, now: datetime, caps: Caps) -> bool:
    """A fixer is in flight if the last dispatch is recent, on this head, and not marked done."""
    events = [m for m in markers if m["kind"] in ("dispatch", "fixer-done")]
    if not events or events[-1]["kind"] != "dispatch":
        return False
    last = events[-1]
    return last["attrs"].get("sha") == head_sha and now - last["at"] < caps.fixer_ttl


def _entry(pr: dict, action: str, reason: str, **extra: object) -> dict:
    return {
        "number": pr["number"],
        "url": pr["url"],
        "author": pr["author"],
        "head_sha": pr["head_sha"],
        "action": action,
        "reason": reason,
        **extra,
    }


def decide(
    pr: dict,
    *,
    now: datetime,
    failure_classes: dict[str, str] | None = None,
    caps: Caps = DEFAULT_CAPS,
    trusted: frozenset[str] | set[str] = frozenset({"rohita5l"}),
) -> dict:
    """Pick the single next action for one normalized PR (first matching rule wins).

    Actions: skip, wait, wait-human-threads, comment-ug-review, comment-integration-test,
    rerun-failed, dispatch-fixer, escalate, merge-ready. `post_ack` is set independently.
    """
    failure_classes = failure_classes or {}
    labels = pr["labels"]
    markers = parse_markers(pr["comments"], trusted)
    head = pr["head_sha"]

    # 0. skip
    if pr["is_draft"]:
        return _entry(pr, "skip", "draft")
    if pr["state"] != "OPEN":
        return _entry(pr, "skip", "not open")
    if LABEL_OPT_IN not in labels:
        return _entry(pr, "skip", "not opted in (no `babysit` label)")
    if LABEL_NEEDS_HUMAN in labels:
        return _entry(pr, "skip", "needs-human")
    if pr["base"] != "main":
        return _entry(pr, "skip", "base is not main")

    # 1. acknowledgement (combines with the action chosen below)
    needs_ack = not any(m["kind"] == "ack" for m in markers)

    def out(action: str, reason: str, **extra: object) -> dict:
        return _entry(pr, action, reason, post_ack=needs_ack, **extra)

    def escalate(reason: str) -> dict:
        return out("escalate", reason)

    fixable = not pr["cross_repo"] or pr["maintainer_can_modify"]
    approved_frozen = LABEL_FACTORY_APPROVAL in labels and pr["approved"]

    def fix(task: str, cap: int, reason: str, **extra: object) -> dict:
        if not fixable:
            return escalate(f"{reason}; fork PR without maintainer edits enabled")
        if _count(markers, "dispatch", kind=task) >= cap:
            return escalate(f"{reason}; {task} attempt cap ({cap}) reached")
        return out("dispatch-fixer", reason, task=task, **extra)

    if inflight_fixer(markers, head, now, caps):
        return out("wait", "fixer in flight")

    # 2. merge conflict (allowed even on approved PRs)
    if pr["mergeable"] == "CONFLICTING":
        return fix("conflict", caps.conflict_fix_attempts, "merge conflict with main")

    # 3. unresolved bot review threads
    bot_threads = [t for t in pr["threads"] if not t["resolved"] and t["author"] == BOT_LOGIN]
    if bot_threads:
        if approved_frozen:
            return out("wait", "approved by factory; not pushing for review threads")
        return fix(
            "review-fix",
            caps.review_fix_rounds,
            f"{len(bot_threads)} unresolved bot review thread(s)",
            thread_ids=[t["id"] for t in bot_threads],
        )

    # 4. failed required checks
    failed = [n for n in REQUIRED_CHECKS if pr["checks"].get(n) == "failure"]
    if failed:
        real = [n for n in failed if failure_classes.get(n, "real") == "real"]
        if real:
            if approved_frozen:
                return out("wait", "approved by factory; not pushing for CI failures")
            return fix("ci-fix", caps.ci_fix_attempts, f"required check(s) failed: {real}")
        if _count(markers, "rerun", sha=head) >= caps.flaky_reruns_per_sha:
            return escalate(
                f"flaky/infra failure of {failed} persists after {caps.flaky_reruns_per_sha} reruns"
            )
        run_ids = sorted({pr["failed_runs"][n] for n in failed if n in pr["failed_runs"]})
        if not run_ids:
            return escalate(f"cannot find the workflow run of failed check(s) {failed}")
        return out(
            "rerun-failed", f"flaky/infra failure of {failed}", run_ids=run_ids, checks=failed
        )

    # 5. ug-review on the current head
    reviews_on_head = [r for r in pr["bot_reviews"] if r["commit"] == head]
    if not reviews_on_head:
        requests = _since(pr["comments"], "/ug-review", pr["head_committed_at"])
        if requests and now - max(c["at"] for c in requests) < caps.review_pending:
            return out("wait", "ug-review requested; waiting for the bot review")
        if len(requests) >= caps.review_requests_per_sha:
            return escalate(f"ug-review produced no review after {len(requests)} requests")
        return out("comment-ug-review", "no ug-review on the current head")

    # 6. review done but not approved
    if LABEL_READY not in labels:
        if now - max(r["at"] for r in reviews_on_head) < caps.label_lag:
            return out("wait", "review just finished; waiting for ready-to-approve")
        why = (
            "touches src/ucode/cli.py (reviewer fails closed)"
            if pr["touches_cli_py"]
            else "reviewer did not recommend approval"
        )
        return escalate(f"ug-review finished without ready-to-approve: {why}")

    # 7. fork integration on the final head
    state = pr["fork_integration"]
    if state is None:
        if now - pr["head_committed_at"] < caps.settle:
            return out("wait", "head just pushed; letting it settle")
        requests = _since(pr["comments"], "/integration-test", pr["head_committed_at"])
        if requests and now - max(c["at"] for c in requests) < caps.integration_pending:
            return out("wait", "integration test requested; waiting for its status")
        if len(requests) >= caps.integration_requests_per_sha:
            return escalate(f"no Fork integration status after {len(requests)} requests")
        return out("comment-integration-test", "no Fork integration status on the head")
    if state in ("failure", "error"):
        requests = _since(pr["comments"], "/integration-test", pr["head_committed_at"])
        if len(requests) >= caps.integration_requests_per_sha:
            return escalate(f"Fork integration {state} on the head after {len(requests)} runs")
        return out("comment-integration-test", f"Fork integration {state}; retrying")
    if state == "pending":
        return out("wait", "Fork integration running")

    # 8. everything green?
    unresolved = [t for t in pr["threads"] if not t["resolved"]]
    if unresolved:
        return out("wait-human-threads", f"{len(unresolved)} unresolved non-bot thread(s)")
    if pr["mergeable"] != "MERGEABLE":
        return out("wait", f"mergeability is {pr['mergeable']}")
    if any(pr["checks"].get(n) != "success" for n in REQUIRED_CHECKS):
        return out("wait", "required checks pending")
    return out("merge-ready", "all merge-readiness conditions met")


def summarize(plan: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in plan:
        counts[entry["action"]] = counts.get(entry["action"], 0) + 1
    return counts


def limit_fixers(plan: list[dict], in_flight: int, caps: Caps = DEFAULT_CAPS) -> list[dict]:
    """Defer dispatches beyond the concurrent-fixer cap (lowest PR numbers go first)."""
    budget = max(caps.max_concurrent_fixers - in_flight, 0)
    for entry in sorted(plan, key=lambda e: e["number"]):
        if entry["action"] != "dispatch-fixer":
            continue
        if budget > 0:
            budget -= 1
        else:
            entry["action"] = "wait"
            entry["reason"] = "fixer concurrency cap reached; will dispatch next run"
    return plan


def render_summary(plan: list[dict], date: str) -> str:
    counts = summarize(plan)
    lines = [
        f"<!-- pr-babysitter:daily date={date} -->",
        f"### {date}",
        "",
        "Counts of the next action per open PR at the time of this scan: "
        + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())),
        "",
    ]
    for title, actions in (
        ("Merge-ready", {"merge-ready"}),
        ("Escalated / needs a human", {"escalate"}),
        ("Waiting on a human thread", {"wait-human-threads"}),
    ):
        rows = [e for e in plan if e["action"] in actions]
        if rows:
            lines.append(f"**{title}**")
            lines += [f"- {e['url']} (@{e['author']}): {e['reason']}" for e in rows]
            lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------
# Normalization of GraphQL nodes (pure)
# --------------------------------------------------------------------------------------------


def _ts(value: str | None) -> datetime:
    if not value:
        return datetime.min.replace(tzinfo=UTC)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _check_state(node: dict) -> str:
    if node.get("status") != "COMPLETED":
        return "pending"
    return "success" if node.get("conclusion") in ("SUCCESS", "NEUTRAL", "SKIPPED") else "failure"


def _status_state(state: str) -> str:
    return {"SUCCESS": "success", "PENDING": "pending", "EXPECTED": "pending"}.get(state, "failure")


def normalize_pr(node: dict) -> dict:
    commit_node = (node["commits"]["nodes"] or [{}])[0].get("commit", {})
    contexts = ((commit_node.get("statusCheckRollup") or {}).get("contexts") or {}).get("nodes", [])
    checks: dict[str, str] = {}
    failed_runs: dict[str, int] = {}
    fork_integration = None
    latest: dict[str, datetime] = {}
    for ctx in contexts:
        if ctx["__typename"] == "CheckRun":
            name, state = ctx["name"], _check_state(ctx)
            started = _ts(ctx.get("startedAt"))
            if name in latest and started < latest[name]:
                continue
            latest[name] = started
            checks[name] = state
            match = re.search(r"/actions/runs/(\d+)", ctx.get("detailsUrl") or "")
            if state == "failure" and match:
                failed_runs[name] = int(match.group(1))
        elif ctx.get("context") == FORK_INTEGRATION_CONTEXT:
            fork_integration = _status_state(ctx["state"])

    latest_review: dict[str, str] = {}
    for review in node["reviews"]["nodes"]:
        if review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED") and review["author"]:
            latest_review[review["author"]["login"]] = review["state"]

    return {
        "number": node["number"],
        "url": node["url"],
        "title": node["title"],
        "author": (node["author"] or {}).get("login", "ghost"),
        "state": node["state"],
        "is_draft": node["isDraft"],
        "base": node["baseRefName"],
        "head_sha": node["headRefOid"],
        "head_committed_at": _ts(commit_node.get("committedDate")),
        "cross_repo": node["isCrossRepository"],
        "maintainer_can_modify": node["maintainerCanModify"],
        "mergeable": node["mergeable"],
        "labels": {label["name"] for label in node["labels"]["nodes"]},
        "approved": "APPROVED" in latest_review.values(),
        "touches_cli_py": any(f["path"] == "src/ucode/cli.py" for f in node["files"]["nodes"]),
        "threads": [
            {
                "id": thread["id"],
                "resolved": thread["isResolved"],
                "author": ((thread["comments"]["nodes"] or [{}])[0].get("author") or {}).get(
                    "login"
                ),
            }
            for thread in node["reviewThreads"]["nodes"]
        ],
        "bot_reviews": [
            {"commit": (r["commit"] or {}).get("oid"), "at": _ts(r["submittedAt"])}
            for r in node["reviews"]["nodes"]
            if (r["author"] or {}).get("login") == BOT_LOGIN
        ],
        "comments": [
            {
                "author": (c["author"] or {}).get("login"),
                "body": c["body"],
                "at": _ts(c["createdAt"]),
            }
            for c in node["comments"]["nodes"]
        ],
        "checks": checks,
        "failed_runs": failed_runs,
        "fork_integration": fork_integration,
    }


# --------------------------------------------------------------------------------------------
# I/O: gh CLI
# --------------------------------------------------------------------------------------------

PR_FIELDS = """
        number url title state isDraft baseRefName headRefOid mergeable
        isCrossRepository maintainerCanModify
        author { login }
        labels(first: 50) { nodes { name } }
        files(first: 100) { nodes { path } }
        reviewThreads(first: 100) { nodes { id isResolved comments(first: 1) { nodes { author { login } } } } }
        reviews(last: 60) { nodes { state submittedAt author { login } commit { oid } } }
        comments(last: 100) { nodes { author { login } body createdAt } }
        commits(last: 1) { nodes { commit { oid committedDate statusCheckRollup { contexts(first: 100) { nodes {
          __typename
          ... on CheckRun { name status conclusion startedAt detailsUrl }
          ... on StatusContext { context state }
        } } } } } }
"""

# Candidates come from a label search, so PRs without the opt-in label are never read.
PR_SEARCH_QUERY = (
    """
query($q: String!, $cursor: String) {
  search(query: $q, type: ISSUE, first: 15, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {"""
    + PR_FIELDS
    + """} }
  }
}
"""
)

MAIN_HISTORY_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef { target { ... on Commit { history(first: 5) { nodes {
      statusCheckRollup { contexts(first: 100) { nodes {
        __typename ... on CheckRun { name status conclusion } } } }
    } } } } }
  }
}
"""


def gh(*args: str, check: bool = True, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["gh", *args], capture_output=True, text=True, input=input_text, check=False
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def graphql(query: str, **variables: str | None) -> dict:
    args = ["api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is not None:
            args += ["-F", f"{key}={value}"]
    for attempt in range(4):
        try:
            return json.loads(gh(*args))["data"]
        except RuntimeError as error:
            # GitHub's GraphQL endpoint intermittently answers 502/504 on large queries.
            if attempt == 3 or not re.search(r"HTTP 50\d", str(error)):
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def fetch_main_failing_checks(repo: str) -> set[str]:
    owner, name = repo.split("/")
    repository = graphql(MAIN_HISTORY_QUERY, owner=owner, name=name)["repository"]
    failing: set[str] = set()
    for commit in repository["defaultBranchRef"]["target"]["history"]["nodes"]:
        rollup = commit["statusCheckRollup"] or {}
        for ctx in (rollup.get("contexts") or {}).get("nodes", []):
            if ctx["__typename"] == "CheckRun" and _check_state(ctx) == "failure":
                failing.add(ctx["name"])
    return failing


def fetch_candidate_prs(repo: str, label: str = LABEL_OPT_IN) -> list[dict]:
    """Open, non-draft, main-based PRs carrying the opt-in label."""
    search = f'repo:{repo} is:pr is:open draft:false base:main label:"{label}"'
    nodes: list[dict] = []
    cursor = None
    for _ in range(100):
        page = graphql(PR_SEARCH_QUERY, q=search, cursor=cursor)["search"]
        nodes += [n for n in page["nodes"] if n]
        if not page["pageInfo"]["hasNextPage"]:
            return [normalize_pr(n) for n in nodes]
        cursor = page["pageInfo"]["endCursor"]
    raise RuntimeError("too many result pages")


def failed_log(repo: str, run_id: int, limit: int = 200_000) -> str:
    return gh("run", "view", str(run_id), "--repo", repo, "--log-failed", check=False)[-limit:]


def build_failure_classes(repo: str, pr: dict, main_failing: set[str]) -> dict[str, str]:
    classes: dict[str, str] = {}
    if pr["is_draft"] or pr["base"] != "main" or LABEL_NEEDS_HUMAN in pr["labels"]:
        return classes  # decide() skips these PRs; do not spend a log download on them
    for name in REQUIRED_CHECKS:
        if pr["checks"].get(name) == "failure":
            log = failed_log(repo, pr["failed_runs"][name]) if name in pr["failed_runs"] else ""
            classes[name] = classify_failure(name, log, main_failing)
    return classes


def comment(repo: str, number: int, body: str) -> None:
    gh("pr", "comment", str(number), "--repo", repo, "--body-file", "-", input_text=body)


def apply_entry(repo: str, entry: dict) -> list[str]:
    """Execute the cheap actions of one plan entry; returns what was done."""
    done = []
    number = entry["number"]
    if entry.get("post_ack"):
        comment(
            repo,
            number,
            f"{ACK_MARKER}\nPR babysitter picked this up, @{entry['author']}: it will fix merge "
            "conflicts (by merging `main`), address `/ug-review` comments, retry flaky CI, and "
            "re-request `/ug-review` and `/integration-test` after pushes. Your own commits "
            f"always win. Remove the `{LABEL_OPT_IN}` label to stop.",
        )
        done.append("ack")
    action = entry["action"]
    if action == "comment-ug-review":
        comment(repo, number, "/ug-review")
    elif action == "comment-integration-test":
        comment(repo, number, "/integration-test")
    elif action == "rerun-failed":
        for run_id in entry["run_ids"]:
            gh("run", "rerun", str(run_id), "--repo", repo, "--failed")
        comment(
            repo,
            number,
            f"pr-babysitter: re-ran failed jobs of {entry['checks']} (flaky/infra failure). "
            + marker("rerun", sha=entry["head_sha"], runs=",".join(map(str, entry["run_ids"]))),
        )
    elif action == "escalate":
        gh("pr", "edit", str(number), "--repo", repo, "--add-label", LABEL_NEEDS_HUMAN)
        comment(
            repo,
            number,
            f"@{entry['author']} pr-babysitter needs a human here: {entry['reason']}. "
            f"I skip this PR until the `{LABEL_NEEDS_HUMAN}` label is removed. "
            + marker("escalated", sha=entry["head_sha"]),
        )
    else:
        return done
    done.append(action)
    return done


def post_daily_summary(repo: str, plan: list[dict], now: datetime) -> str:
    date = now.strftime("%Y-%m-%d")
    issues = json.loads(
        gh(
            "issue", "list", "--repo", repo, "--state", "open", "--search",
            f'"{SUMMARY_ISSUE_TITLE}" in:title', "--json", "number,title",
        )
    )  # fmt: skip
    body = render_summary(plan, date)
    number = next((i["number"] for i in issues if i["title"] == SUMMARY_ISSUE_TITLE), None)
    if number is None:
        url = gh(
            "issue", "create", "--repo", repo, "--title", SUMMARY_ISSUE_TITLE, "--body", body
        ).strip()
        return f"created {url}"
    existing = json.loads(
        gh("issue", "view", str(number), "--repo", repo, "--json", "comments,body")
    )
    seen = [existing["body"], *(c["body"] for c in existing["comments"])]
    if any(f"pr-babysitter:daily date={date}" in b for b in seen):
        return "already posted today"
    gh("issue", "comment", str(number), "--repo", repo, "--body-file", "-", input_text=body)
    return f"commented on #{number}"


def pr_head(repo: str, number: int) -> str:
    return gh(
        "pr", "view", str(number), "--repo", repo, "--json", "headRefOid", "-q", ".headRefOid"
    ).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    sub = parser.add_subparsers(dest="command")

    scan_p = sub.add_parser("scan", help="print the plan (default command)")
    for p in (parser, scan_p):
        p.add_argument("--apply", action="store_true", help="execute cheap actions")
        p.add_argument("--daily-summary", action="store_true", help="with --apply: daily issue")
        p.add_argument(
            "--label", default=LABEL_OPT_IN, help="dry-run only: scan PRs with this label instead"
        )
        p.add_argument("--only", type=int, action="append", help="restrict to these PR numbers")

    mark_p = sub.add_parser("mark", help="record a fixer dispatch / completion marker")
    mark_p.add_argument("--pr", type=int, required=True)
    mark_p.add_argument("--kind", required=True, choices=["dispatch", "fixer-done"])
    mark_p.add_argument("--task", choices=["conflict", "review-fix", "ci-fix"])
    mark_p.add_argument("--sha", required=True)
    mark_p.add_argument("--outcome", default="")

    esc_p = sub.add_parser("escalate", help="label babysit:needs-human and mention the author")
    esc_p.add_argument("--pr", type=int, required=True)
    esc_p.add_argument("--reason", required=True)

    guard_p = sub.add_parser("guard", help="exit 0 only if the PR head still equals --start-sha")
    guard_p.add_argument("--pr", type=int, required=True)
    guard_p.add_argument("--start-sha", required=True)

    args = parser.parse_args(argv)
    repo = args.repo

    if args.command == "mark":
        attrs = {"sha": args.sha}
        if args.kind == "dispatch":
            attrs["kind"] = args.task
        elif args.outcome:
            attrs["outcome"] = args.outcome
        comment(repo, args.pr, f"pr-babysitter: {args.kind} {marker(args.kind, **attrs)}")
        return 0
    if args.command == "escalate":
        info = json.loads(
            gh("pr", "view", str(args.pr), "--repo", repo, "--json", "author,headRefOid")
        )
        entry = {
            "number": args.pr,
            "action": "escalate",
            "author": info["author"]["login"],
            "head_sha": info["headRefOid"],
            "reason": args.reason,
        }
        print(apply_entry(repo, entry))
        return 0
    if args.command == "guard":
        remote = pr_head(repo, args.pr)
        ok = fixer_may_push(args.start_sha, remote)
        print("ok" if ok else f"abort: head moved {args.start_sha[:8]} -> {remote[:8]}")
        return 0 if ok else 1

    if args.apply and args.label != LABEL_OPT_IN:
        parser.error("--label is dry-run only")
    now = datetime.now(UTC)
    prs = fetch_candidate_prs(repo, args.label)
    main_failing = fetch_main_failing_checks(repo)
    if args.only:
        prs = [p for p in prs if p["number"] in args.only]
    if args.label != LABEL_OPT_IN:
        for pr in prs:  # dry-run simulation: pretend these PRs opted in
            pr["labels"].add(LABEL_OPT_IN)
    trusted = {"rohita5l", gh("api", "user", "-q", ".login").strip()}
    plan = []
    for pr in prs:
        classes = build_failure_classes(repo, pr, main_failing)
        plan.append(decide(pr, now=now, failure_classes=classes, trusted=trusted))

    in_flight = sum(
        1
        for pr in prs
        if inflight_fixer(parse_markers(pr["comments"], trusted), pr["head_sha"], now, DEFAULT_CAPS)
    )
    plan = limit_fixers(plan, in_flight)

    applied = {}
    if args.apply:
        for entry in plan:
            applied[entry["number"]] = apply_entry(repo, entry) if entry["action"] != "skip" else []
    result = {
        "dry_run": not args.apply,
        "main_failing_checks": sorted(main_failing),
        "counts": summarize(plan),
        "plan": plan,
        "applied": applied,
    }
    if args.apply and args.daily_summary:
        result["daily_summary"] = post_daily_summary(repo, plan, now)
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
