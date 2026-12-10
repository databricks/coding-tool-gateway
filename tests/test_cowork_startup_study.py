import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.cowork_startup_study import summarize

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA = "a" * 40
PHASE_REPORTS = {
    "inference": "result.json",
    "file": "file/result.json",
    "skill": "skill/result.json",
    "routing-on": "routing-on/result.json",
    "routing-off": "routing-off/result.json",
    "mcp": "mcp/result.json",
}
STARTUP_JOURNEYS = {"inference-file", "skill-routing-on", "routing-off"}
TERMINAL_CAPABILITIES = {"inference-file", "skill-routing-on", "routing-off", "mcp"}


def ready(journey):
    return {
        "schemaVersion": 2,
        "journeyId": journey,
        "firstStartupOutcome": "success",
        "firstFailureReason": None,
        "finalStartupOutcome": "success",
        "startupAttemptCount": 1,
        "recovered": False,
        "complete": True,
    }


@pytest.fixture
def evidence(tmp_path):
    for phase, filename in PHASE_REPORTS.items():
        path = tmp_path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        report = {"responseAsserted": True}
        if phase != "inference":
            report.update(capability=phase, passed=True)
        path.write_text(json.dumps(report))
    (tmp_path / "version.txt").write_text("4.23118.0\n")
    for capability in TERMINAL_CAPABILITIES:
        (tmp_path / f"terminal-outcome-{capability}.json").write_text(
            json.dumps(
                {"schemaVersion": 1, "capability": capability, "passed": True, "complete": True}
            )
        )
    records = [ready(journey) for journey in sorted(STARTUP_JOURNEYS)]
    (tmp_path / "startup-recovery.json").write_text(
        json.dumps({"schemaVersion": 1, "journeys": records})
    )
    return tmp_path


def result(evidence, native_outcome="success"):
    return summarize(
        evidence, sample=1, source_sha=SOURCE_SHA, run_id="123", native_outcome=native_outcome
    )


def change_startup(evidence, **updates):
    path = evidence / "startup-recovery.json"
    envelope = json.loads(path.read_text())
    envelope["journeys"][0].update(updates)
    path.write_text(json.dumps(envelope))


@pytest.mark.parametrize("attempt_count", [2, 3, 6])
@pytest.mark.parametrize("final_outcome", ["success", "failure"])
def test_recovery_keeps_first_failure_in_study_counts(evidence, final_outcome, attempt_count):
    recovered = final_outcome == "success"
    change_startup(
        evidence,
        firstStartupOutcome="failure",
        firstFailureReason="native_vm_connection_timeout",
        finalStartupOutcome=final_outcome,
        startupAttemptCount=attempt_count,
        recovered=recovered,
    )

    summary = result(evidence)

    assert summary["passed"] is recovered
    assert summary["firstAttemptStartupFailures"] == 1
    assert summary["nativeTimeoutFirstAttempts"] == 1
    assert summary["recoveredStartups"] == int(recovered)
    assert summary["finalStartupFailures"] == int(not recovered)


@pytest.mark.parametrize("phase", list(PHASE_REPORTS))
@pytest.mark.parametrize("failure", ["failed", "missing", "malformed"])
def test_every_native_phase_remains_required_even_when_workflow_is_green(evidence, phase, failure):
    path = evidence / PHASE_REPORTS[phase]
    if failure == "missing":
        path.unlink()
    elif failure == "malformed":
        path.write_text("{broken")
    else:
        path.write_text('{"passed": false, "responseAsserted": false}')

    summary = result(evidence)

    assert summary["passed"] is False
    assert summary["phaseResults"][phase] is False
    assert summary["firstAttemptStartupFailures"] == 0
    assert summary["recoveredStartups"] == 0


@pytest.mark.parametrize(
    "updates",
    [
        {"schemaVersion": True},
        {"journeyId": []},
        {"firstStartupOutcome": []},
        {"startupAttemptCount": True},
        {"startupAttemptCount": 7},
        {"startupAttemptCount": 2},
        {"recovered": True},
        {"complete": "true"},
        {"firstStartupOutcome": "unknown", "finalStartupOutcome": "unknown"},
        {"firstFailureReason": "secret-unsupported-reason"},
    ],
)
def test_invalid_recovery_evidence_fails_without_exposing_its_contents(evidence, updates):
    change_startup(evidence, **updates)

    summary = result(evidence)

    assert summary["passed"] is False
    assert "secret-unsupported-reason" not in json.dumps(summary)


def test_legacy_schema_one_retains_two_attempt_limit(evidence):
    change_startup(
        evidence,
        schemaVersion=1,
        firstStartupOutcome="failure",
        firstFailureReason="native_vm_connection_timeout",
        finalStartupOutcome="success",
        startupAttemptCount=2,
        recovered=True,
    )
    assert result(evidence)["passed"] is True

    change_startup(evidence, startupAttemptCount=3)
    assert result(evidence)["passed"] is False


def test_missing_and_incomplete_startup_records_are_not_successes(evidence):
    change_startup(
        evidence,
        firstStartupOutcome="unknown",
        finalStartupOutcome="unknown",
        complete=False,
    )
    assert result(evidence)["passed"] is False
    assert result(evidence)["incompleteStartups"] == 1

    (evidence / "startup-recovery.json").unlink()
    summary = result(evidence)
    assert summary["passed"] is False
    assert set(summary["missingStartupJourneys"]) == STARTUP_JOURNEYS


@pytest.mark.parametrize("conflicting", [False, True])
def test_duplicate_captures_never_double_count_startups(evidence, conflicting):
    path = evidence / "startup-recovery.json"
    envelope = json.loads(path.read_text())
    duplicate = dict(envelope["journeys"][0])
    if conflicting:
        duplicate["complete"] = False
    envelope["journeys"].append(duplicate)
    path.write_text(json.dumps(envelope))

    summary = result(evidence)

    assert summary["passed"] is not conflicting
    assert len(summary["startupJourneys"]) == (0 if conflicting else 3)
    assert len(summary["missingStartupJourneys"]) == (3 if conflicting else 0)


def test_duplicate_json_keys_cannot_turn_a_failed_phase_into_a_pass(evidence):
    (evidence / "file/result.json").write_text(
        '{"responseAsserted": false, "responseAsserted": true, "passed": true}'
    )
    assert result(evidence)["passed"] is False


def test_failed_native_workflow_cannot_be_overruled_by_successful_reports(evidence):
    summary = result(evidence, native_outcome="failure")
    assert summary["passed"] is False
    assert summary["errors"] == ["native workflow did not succeed"]


@pytest.mark.parametrize("capability", sorted(TERMINAL_CAPABILITIES))
@pytest.mark.parametrize("failure", ["failed", "pending", "missing", "malformed"])
def test_wrapper_cleanup_failure_cannot_be_softened_by_quarantine(evidence, capability, failure):
    path = evidence / f"terminal-outcome-{capability}.json"
    if failure == "missing":
        path.unlink()
    elif failure == "malformed":
        path.write_text("{")
    else:
        path.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "capability": capability,
                    "passed": False,
                    "complete": failure != "pending",
                }
            )
        )
    summary = result(evidence)
    assert all(summary["phaseResults"].values())
    assert summary["passed"] is False
    assert summary["wrapperResults"][capability] is False


def test_cli_writes_failed_verdict_for_missing_artifacts(tmp_path):
    output = tmp_path / "verdict.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/cowork_startup_study.py"),
            str(tmp_path / "missing"),
            "--sample",
            "1",
            "--source-sha",
            SOURCE_SHA,
            "--run-id",
            "123",
            "--native-outcome",
            "failure",
            "--output",
            str(output),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 1, completed.stderr
    summary = json.loads(output.read_text())
    assert summary["passed"] is False
    assert summary["sourceSha"] == SOURCE_SHA
    assert summary["runId"] == "123"
    assert summary["missingStartupJourneys"]


def test_study_uses_pinned_full_journey_and_disables_human_notifications():
    workflow = (ROOT / ".github/workflows/harness-latest.yml").read_text()
    jobs = {block.split(":", 1)[0]: block for block in re.split(r"\n  (?=\S)", workflow)[1:]}
    for name in ("resolve-versions", "harness-latest", "notify"):
        assert "inputs.cowork_startup_study != true" in jobs[name]
    native = jobs["cowork-startup-native"]
    assert "uses: ./.github/workflows/cowork.yml" in native
    assert "cached_desktop_only: true" in native
    sources = native.split("macos_sources: '", 1)[1].split("'", 1)[0]
    (source,) = json.loads(sources)
    assert source["id"] == "databricks"
    assert set(source["checks"]) == {"file", "skill", "routing-on", "routing-off", "mcp"}
    verdict = jobs["cowork-study-result"]
    assert "needs: [cowork-study-preflight, cowork-startup-native]" in verdict
    assert "always()" in verdict
