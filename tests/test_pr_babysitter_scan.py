"""Decision-logic tests for factory/pr-babysitter/scan.py (pure functions only; no network)."""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCAN_PATH = Path(__file__).resolve().parent.parent / "factory" / "pr-babysitter" / "scan.py"
_spec = importlib.util.spec_from_file_location("pr_babysitter_scan", SCAN_PATH)
scan = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = scan
_spec.loader.exec_module(scan)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
HEAD = "a" * 40
OLD_HEAD = "b" * 40
ME = "rohita5l"


def ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


def comment(body: str, minutes_ago: float, author: str = ME) -> dict:
    return {"author": author, "body": body, "at": ago(minutes_ago)}


def make_pr(**overrides) -> dict:
    """A PR that is fully merge-ready and already acknowledged; tests break one thing at a time."""
    pr = {
        "number": 7,
        "url": "https://github.com/databricks/unity-gateway/pull/7",
        "author": "alice",
        "state": "OPEN",
        "is_draft": False,
        "base": "main",
        "head_sha": HEAD,
        "head_committed_at": ago(120),
        "cross_repo": False,
        "maintainer_can_modify": False,
        "mergeable": "MERGEABLE",
        "labels": {"babysit", "ready-to-approve"},
        "approved": False,
        "touches_cli_py": False,
        "threads": [],
        "bot_reviews": [{"commit": HEAD, "at": ago(60)}],
        "comments": [comment(f"{scan.ACK_MARKER} hi", 200)],
        "checks": {"test": "success", "e2e": "success"},
        "failed_runs": {},
        "fork_integration": "success",
    }
    pr.update(overrides)
    return pr


def run(pr: dict, **kwargs) -> dict:
    kwargs.setdefault("enabled", True)
    return scan.decide(pr, now=NOW, trusted={ME}, **kwargs)


def dispatch_marker(kind: str, minutes_ago: float, sha: str = HEAD) -> dict:
    return comment(scan.marker("dispatch", kind=kind, sha=sha), minutes_ago)


def bot_thread(resolved: bool = False, author: str = "github-actions") -> dict:
    return {"id": "T1", "resolved": resolved, "author": author}


class TestSkips:
    def test_merge_ready_baseline(self):
        assert run(make_pr())["action"] == "merge-ready"

    @pytest.mark.parametrize(
        ("overrides", "reason"),
        [
            ({"is_draft": True}, "draft"),
            ({"state": "CLOSED"}, "not open"),
            ({"state": "MERGED"}, "not open"),
            ({"labels": {"ready-to-approve"}}, "not opted in"),
            ({"labels": {"babysit", "babysit:needs-human"}}, "needs-human"),
            ({"base": "release"}, "base is not main"),
        ],
    )
    def test_skipped(self, overrides, reason):
        entry = run(make_pr(**overrides))
        assert entry["action"] == "skip"
        assert reason in entry["reason"]

    def test_kill_switch_wins_over_everything(self):
        pr = make_pr(mergeable="CONFLICTING")
        assert run(pr, enabled=False) == run(pr, enabled=False)
        assert run(pr, enabled=False)["action"] == "skip"
        assert "kill switch" in run(pr, enabled=False)["reason"]

    def test_skipped_pr_never_gets_ack(self):
        assert "post_ack" not in run(make_pr(is_draft=True, comments=[]))


class TestAck:
    def test_ack_when_missing_combines_with_next_action(self):
        entry = run(make_pr(comments=[], mergeable="CONFLICTING"))
        assert entry["post_ack"] is True
        assert entry["action"] == "dispatch-fixer"

    def test_ack_never_repeated(self):
        assert run(make_pr())["post_ack"] is False

    def test_ack_marker_from_untrusted_author_does_not_count(self):
        pr = make_pr(comments=[comment(scan.ACK_MARKER, 100, author="mallory")])
        assert run(pr)["post_ack"] is True


class TestConflict:
    def test_conflict_dispatches_conflict_fixer(self):
        entry = run(make_pr(mergeable="CONFLICTING"))
        assert (entry["action"], entry["task"]) == ("dispatch-fixer", "conflict")

    def test_conflict_cap_escalates(self):
        comments = [
            comment(scan.ACK_MARKER, 300),
            dispatch_marker("conflict", 200, OLD_HEAD),
            dispatch_marker("conflict", 100, OLD_HEAD),
        ]
        entry = run(make_pr(mergeable="CONFLICTING", comments=comments))
        assert entry["action"] == "escalate"

    def test_conflict_allowed_on_factory_approved_pr(self):
        pr = make_pr(
            mergeable="CONFLICTING", labels={"babysit", "ci-factory-approval"}, approved=True
        )
        assert run(pr)["action"] == "dispatch-fixer"

    def test_fork_without_maintainer_edits_escalates(self):
        entry = run(make_pr(mergeable="CONFLICTING", cross_repo=True))
        assert entry["action"] == "escalate"
        assert "fork" in entry["reason"]

    def test_fork_with_maintainer_edits_is_fixable(self):
        pr = make_pr(mergeable="CONFLICTING", cross_repo=True, maintainer_can_modify=True)
        assert run(pr)["action"] == "dispatch-fixer"


class TestInflightFixer:
    def test_recent_dispatch_on_same_head_waits(self):
        pr = make_pr(mergeable="CONFLICTING", comments=[dispatch_marker("conflict", 10)])
        entry = run(pr)
        assert (entry["action"], entry["reason"]) == ("wait", "fixer in flight")

    def test_done_marker_ends_flight(self):
        comments = [
            dispatch_marker("conflict", 10),
            comment(scan.marker("fixer-done", sha=HEAD), 5),
        ]
        pr = make_pr(mergeable="CONFLICTING", comments=comments + [comment(scan.ACK_MARKER, 99)])
        assert run(pr)["action"] == "dispatch-fixer"

    def test_stale_dispatch_ends_flight(self):
        pr = make_pr(mergeable="CONFLICTING", comments=[dispatch_marker("conflict", 90)])
        assert run(pr)["action"] == "dispatch-fixer"

    def test_dispatch_on_older_head_ends_flight(self):
        pr = make_pr(mergeable="CONFLICTING", comments=[dispatch_marker("conflict", 5, OLD_HEAD)])
        assert run(pr)["action"] == "dispatch-fixer"


class TestReviewThreads:
    def test_unresolved_bot_thread_dispatches(self):
        entry = run(make_pr(threads=[bot_thread()]))
        assert (entry["action"], entry["task"]) == ("dispatch-fixer", "review-fix")
        assert entry["thread_ids"] == ["T1"]

    def test_resolved_bot_thread_ignored(self):
        assert run(make_pr(threads=[bot_thread(resolved=True)]))["action"] == "merge-ready"

    def test_round_cap_escalates(self):
        comments = [comment(scan.ACK_MARKER, 900)] + [
            dispatch_marker("review-fix", 600 - i * 100, OLD_HEAD) for i in range(3)
        ]
        entry = run(make_pr(threads=[bot_thread()], comments=comments))
        assert entry["action"] == "escalate"
        assert "cap" in entry["reason"]

    def test_two_rounds_still_dispatch(self):
        comments = [comment(scan.ACK_MARKER, 900)] + [
            dispatch_marker("review-fix", 600 - i * 100, OLD_HEAD) for i in range(2)
        ]
        assert run(make_pr(threads=[bot_thread()], comments=comments))["action"] == "dispatch-fixer"

    def test_factory_approved_pr_is_not_pushed_to(self):
        pr = make_pr(
            threads=[bot_thread()], labels={"babysit", "ci-factory-approval"}, approved=True
        )
        assert run(pr)["action"] == "wait"

    def test_label_without_approval_still_fixable(self):
        pr = make_pr(threads=[bot_thread()], labels={"babysit", "ci-factory-approval"})
        assert run(pr)["action"] == "dispatch-fixer"

    def test_human_thread_blocks_ready_but_is_not_fixed(self):
        entry = run(make_pr(threads=[bot_thread(author="bob")]))
        assert entry["action"] == "wait-human-threads"


class TestFailedChecks:
    failed = {"checks": {"test": "failure", "e2e": "success"}, "failed_runs": {"test": 99}}

    def test_flake_reruns(self):
        entry = run(make_pr(**self.failed), failure_classes={"test": "flake"})
        assert entry["action"] == "rerun-failed"
        assert entry["run_ids"] == [99]

    def test_two_reruns_on_this_head_escalate(self):
        reruns = [comment(scan.marker("rerun", sha=HEAD, n=i), 50 - i) for i in (1, 2)]
        pr = make_pr(**self.failed, comments=[comment(scan.ACK_MARKER, 99), *reruns])
        assert run(pr, failure_classes={"test": "flake"})["action"] == "escalate"

    def test_reruns_on_older_head_do_not_count(self):
        reruns = [comment(scan.marker("rerun", sha=OLD_HEAD), 50 - i) for i in (1, 2)]
        pr = make_pr(**self.failed, comments=[comment(scan.ACK_MARKER, 99), *reruns])
        assert run(pr, failure_classes={"test": "flake"})["action"] == "rerun-failed"

    def test_real_failure_dispatches_ci_fix(self):
        entry = run(make_pr(**self.failed), failure_classes={"test": "real"})
        assert (entry["action"], entry["task"]) == ("dispatch-fixer", "ci-fix")

    def test_unclassified_failure_is_real(self):
        assert run(make_pr(**self.failed))["task"] == "ci-fix"

    def test_real_failure_cap_escalates(self):
        comments = [comment(scan.ACK_MARKER, 900)] + [
            dispatch_marker("ci-fix", 600 - i * 100, OLD_HEAD) for i in range(2)
        ]
        pr = make_pr(**self.failed, comments=comments)
        assert run(pr, failure_classes={"test": "real"})["action"] == "escalate"

    def test_real_wins_over_flake(self):
        pr = make_pr(
            checks={"test": "failure", "e2e": "failure"}, failed_runs={"test": 1, "e2e": 2}
        )
        entry = run(pr, failure_classes={"test": "flake", "e2e": "real"})
        assert entry["task"] == "ci-fix"

    def test_missing_run_id_escalates(self):
        pr = make_pr(checks={"test": "failure", "e2e": "success"})
        assert run(pr, failure_classes={"test": "flake"})["action"] == "escalate"

    def test_approved_pr_not_pushed_for_real_failure(self):
        pr = make_pr(**self.failed, labels={"babysit", "ci-factory-approval"}, approved=True)
        assert run(pr, failure_classes={"test": "real"})["action"] == "wait"

    def test_conflict_precedes_review_threads_precedes_failures(self):
        pr = make_pr(mergeable="CONFLICTING", threads=[bot_thread()], **self.failed)
        assert run(pr)["task"] == "conflict"
        pr = make_pr(threads=[bot_thread()], **self.failed)
        assert run(pr)["task"] == "review-fix"


class TestClassifyFailure:
    def test_also_failing_on_main_is_flake(self):
        assert scan.classify_failure("e2e", "assert 1 == 2", {"e2e"}) == "flake"

    @pytest.mark.parametrize(
        "log",
        [
            "The runner has received a shutdown signal",
            "requests.exceptions.ReadTimeout: HTTPSConnectionPool",
            "Temporary failure in name resolution",
            "ERROR: HTTP 503 from registry",
            "No space left on device",
        ],
    )
    def test_infra_log_is_flake(self, log):
        assert scan.classify_failure("test", log, set()) == "flake"

    def test_assertion_failure_is_real(self):
        log = "FAILED tests/test_x.py::test_y - AssertionError: assert 1 == 2"
        assert scan.classify_failure("test", log, {"e2e"}) == "real"

    def test_empty_log_is_real(self):
        assert scan.classify_failure("test", "", set()) == "real"


class TestUgReview:
    def test_no_review_on_head_requests_it(self):
        entry = run(make_pr(bot_reviews=[{"commit": OLD_HEAD, "at": ago(500)}], labels={"babysit"}))
        assert entry["action"] == "comment-ug-review"

    def test_recent_request_waits(self):
        pr = make_pr(
            bot_reviews=[], comments=[comment(scan.ACK_MARKER, 99), comment("/ug-review", 10)]
        )
        assert run(pr)["action"] == "wait"

    def test_request_before_head_commit_does_not_count(self):
        pr = make_pr(
            bot_reviews=[],
            head_committed_at=ago(30),
            comments=[comment(scan.ACK_MARKER, 99), comment("/ug-review", 40, author="alice")],
        )
        assert run(pr)["action"] == "comment-ug-review"

    def test_request_by_anyone_counts(self):
        pr = make_pr(
            bot_reviews=[],
            comments=[comment(scan.ACK_MARKER, 99), comment("/ug-review", 5, author="alice")],
        )
        assert run(pr)["action"] == "wait"

    def test_old_unanswered_request_is_retried(self):
        pr = make_pr(
            bot_reviews=[], comments=[comment(scan.ACK_MARKER, 199), comment("/ug-review", 100)]
        )
        assert run(pr)["action"] == "comment-ug-review"

    def test_three_unanswered_requests_escalate(self):
        requests = [comment("/ug-review", 110 - 10 * i) for i in range(3)]
        pr = make_pr(bot_reviews=[], comments=[comment(scan.ACK_MARKER, 199), *requests])
        assert run(pr)["action"] == "escalate"


class TestReviewOutcome:
    def test_review_without_label_escalates_after_lag(self):
        entry = run(make_pr(labels={"babysit"}))
        assert entry["action"] == "escalate"
        assert "ready-to-approve" in entry["reason"]

    def test_cli_py_is_called_out(self):
        entry = run(make_pr(labels={"babysit"}, touches_cli_py=True))
        assert "cli.py" in entry["reason"]

    def test_fresh_review_waits_for_label(self):
        pr = make_pr(labels={"babysit"}, bot_reviews=[{"commit": HEAD, "at": ago(2)}])
        assert run(pr)["action"] == "wait"

    def test_review_of_older_head_is_not_approval(self):
        pr = make_pr(bot_reviews=[{"commit": OLD_HEAD, "at": ago(60)}])
        assert run(pr)["action"] == "comment-ug-review"


class TestForkIntegration:
    def test_missing_status_requests_integration_test(self):
        entry = run(make_pr(fork_integration=None))
        assert entry["action"] == "comment-integration-test"

    def test_fresh_head_settles_first(self):
        pr = make_pr(fork_integration=None, head_committed_at=ago(2))
        assert run(pr)["action"] == "wait"

    def test_recent_request_waits(self):
        pr = make_pr(
            fork_integration=None,
            comments=[comment(scan.ACK_MARKER, 199), comment("/integration-test", 15)],
        )
        assert run(pr)["action"] == "wait"

    def test_stale_requests_escalate_at_cap(self):
        requests = [comment("/integration-test", 100 - 20 * i) for i in range(2)]
        pr = make_pr(fork_integration=None, comments=[comment(scan.ACK_MARKER, 199), *requests])
        assert run(pr)["action"] == "escalate"

    def test_pending_waits(self):
        assert run(make_pr(fork_integration="pending"))["action"] == "wait"

    def test_failure_retries_once_then_escalates(self):
        first = [comment(scan.ACK_MARKER, 199), comment("/integration-test", 60)]
        assert run(make_pr(fork_integration="failure", comments=first))["action"] == (
            "comment-integration-test"
        )
        second = [*first, comment("/integration-test", 30)]
        assert run(make_pr(fork_integration="failure", comments=second))["action"] == "escalate"

    def test_integration_requested_only_after_review_is_approved(self):
        pr = make_pr(fork_integration=None, labels={"babysit"})
        assert run(pr)["action"] == "escalate"


class TestReadyAndWaiting:
    def test_pending_required_check_waits(self):
        pr = make_pr(checks={"test": "pending", "e2e": "success"})
        assert run(pr)["action"] == "wait"

    def test_missing_required_check_waits(self):
        assert run(make_pr(checks={"test": "success"}))["action"] == "wait"

    def test_unknown_mergeability_waits(self):
        assert run(make_pr(mergeable="UNKNOWN"))["action"] == "wait"

    def test_merge_ready_is_report_only(self):
        entry = run(make_pr())
        assert entry["action"] == "merge-ready"
        assert set(entry) >= {"number", "url", "reason"}


class TestMarkers:
    def test_roundtrip_and_ordering(self):
        comments = [
            comment(scan.marker("rerun", sha=HEAD, n=2), 5),
            comment(f"text {scan.marker('rerun', sha=HEAD, n=1)}", 10),
            comment(scan.marker("rerun", sha=HEAD), 1, author="mallory"),
        ]
        markers = scan.parse_markers(comments, {ME})
        assert [m["attrs"]["n"] for m in markers] == ["1", "2"]
        assert markers[0]["attrs"]["sha"] == HEAD

    def test_marker_without_attrs(self):
        assert scan.parse_markers([comment(scan.ACK_MARKER, 1)], {ME})[0]["kind"] == "ack"


class TestAuthorWins:
    def test_push_allowed_when_head_unchanged(self):
        assert scan.fixer_may_push(HEAD, HEAD)

    def test_push_refused_when_author_pushed_meanwhile(self):
        assert not scan.fixer_may_push(HEAD, OLD_HEAD)

    def test_push_refused_without_start_sha(self):
        assert not scan.fixer_may_push("", "")


class TestPlanHelpers:
    def _plan(self, n):
        return [
            {"number": i, "action": "dispatch-fixer", "reason": "x", "url": "", "author": "a"}
            for i in range(1, n + 1)
        ]

    def test_concurrency_cap_defers_extra_dispatches(self):
        plan = scan.limit_fixers(self._plan(5), in_flight=0)
        assert [e["action"] for e in plan] == ["dispatch-fixer"] * 3 + ["wait"] * 2

    def test_in_flight_fixers_use_up_the_budget(self):
        plan = scan.limit_fixers(self._plan(3), in_flight=2)
        assert [e["action"] for e in plan] == ["dispatch-fixer", "wait", "wait"]

    def test_summarize(self):
        assert scan.summarize([{"action": "wait"}, {"action": "wait"}, {"action": "skip"}]) == {
            "wait": 2,
            "skip": 1,
        }

    def test_summary_lists_ready_and_escalated(self):
        plan = [
            {"number": 1, "action": "merge-ready", "reason": "ok", "url": "u1", "author": "a"},
            {"number": 2, "action": "escalate", "reason": "stuck", "url": "u2", "author": "b"},
        ]
        text = scan.render_summary(plan, "2026-12-08")
        assert "pr-babysitter:daily date=2026-12-08" in text
        assert "u1" in text and "u2" in text and "stuck" in text


class TestNormalize:
    def _node(self, contexts):
        return {
            "number": 1,
            "url": "u",
            "title": "t",
            "state": "OPEN",
            "isDraft": False,
            "baseRefName": "main",
            "headRefOid": HEAD,
            "mergeable": "MERGEABLE",
            "isCrossRepository": False,
            "maintainerCanModify": False,
            "author": {"login": "alice"},
            "labels": {"nodes": [{"name": "babysit"}]},
            "files": {"nodes": [{"path": "src/ucode/cli.py"}]},
            "reviewThreads": {"nodes": []},
            "reviews": {"nodes": []},
            "comments": {"nodes": []},
            "commits": {
                "nodes": [
                    {
                        "commit": {
                            "committedDate": "2026-12-08T10:00:00Z",
                            "statusCheckRollup": {"contexts": {"nodes": contexts}},
                        }
                    }
                ]
            },
        }

    def test_checks_and_fork_integration(self):
        contexts = [
            {
                "__typename": "CheckRun",
                "name": "test",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
                "startedAt": "2026-12-08T10:01:00Z",
                "detailsUrl": "https://github.com/o/r/actions/runs/123/job/4",
            },
            {
                "__typename": "CheckRun",
                "name": "e2e",
                "status": "IN_PROGRESS",
                "conclusion": None,
                "startedAt": "2026-12-08T10:01:00Z",
                "detailsUrl": "",
            },
            {"__typename": "StatusContext", "context": "Fork integration", "state": "SUCCESS"},
        ]
        pr = scan.normalize_pr(self._node(contexts))
        assert pr["checks"] == {"test": "failure", "e2e": "pending"}
        assert pr["failed_runs"] == {"test": 123}
        assert pr["fork_integration"] == "success"
        assert pr["touches_cli_py"] is True

    def test_rerun_attempt_supersedes_older_failure(self):
        def check(conclusion, started):
            return {
                "__typename": "CheckRun",
                "name": "test",
                "status": "COMPLETED",
                "conclusion": conclusion,
                "startedAt": started,
                "detailsUrl": "",
            }

        contexts = [
            check("SUCCESS", "2026-12-08T11:00:00Z"),
            check("FAILURE", "2026-12-08T10:00:00Z"),
        ]
        assert scan.normalize_pr(self._node(contexts))["checks"]["test"] == "success"
