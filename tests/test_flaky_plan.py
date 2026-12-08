from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import flaky_plan

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = REPO_ROOT / ".github/workflows/integration.yml"


def _entry(test_id: str, **extra) -> dict[str, object]:
    return {"test_id": test_id, "reason": "2/10 failed", "failing_lanes": []} | extra


def test_route_tests_splits_pytest_ids_by_suite():
    routed = flaky_plan.route_tests(
        [
            _entry("tests/test_cli.py::TestK::test_a"),
            _entry("tests/test_e2e.py::TestClaudeLaunch::test_launch[param]"),
            _entry("tests/test_e2e.py::TestGeminiAuthRecovery::test_r"),
            _entry("tests/test_e2e.py::test_plain_gateway_case"),
            _entry("tests/native_claude/test_mod.py::test_m"),
            _entry("tests/integration/test_installation.py::test_i"),
            _entry("tests/e2e_cuj/test_cuj3_mcp.py::test_c"),
            _entry("tests/native_claude/test_cowork_display.py::test_d"),
            _entry("cowork::macos::databricks::file"),
        ]
    )
    assert routed["unit"] == ["tests/test_cli.py::TestK::test_a"]
    assert routed["e2e"] == {
        "claude": ["tests/test_e2e.py::TestClaudeLaunch::test_launch[param]"],
        "gemini": ["tests/test_e2e.py::TestGeminiAuthRecovery::test_r"],
        "gateway": ["tests/test_e2e.py::test_plain_gateway_case"],
    }
    assert routed["claude_mod"] == ["tests/native_claude/test_mod.py::test_m"]
    # test_cowork_display.py only runs on the managed-policy leg of ci.yml's claude-mod.
    assert routed["claude_mod_managed_only"] == [
        "tests/native_claude/test_cowork_display.py::test_d"
    ]
    # The integration and CUJ lanes select cases by marker, not id, so their ids are
    # unrouted rather than mis-routed to a lane that cannot run them.
    assert routed["unrouted"] == [
        "tests/integration/test_installation.py::test_i",
        "tests/e2e_cuj/test_cuj3_mcp.py::test_c",
    ]
    assert routed["cowork"] == ["cowork::macos::databricks::file"]


@pytest.mark.parametrize(
    ("test_id", "group"),
    [
        ("tests/test_e2e.py::TestClaudeLaunch::test_a", "claude"),
        ("tests/test_e2e.py::TestConfigureSubset::test_a", "claude"),
        ("tests/test_e2e.py::TestCodexLaunch::test_a", "codex"),
        ("tests/test_e2e.py::TestGeminiLaunch::test_a", "gemini"),
        ("tests/test_e2e.py::TestGeminiFreshInstall::test_a", "gemini"),
        ("tests/test_e2e.py::TestOpencodeLaunch::test_a", "opencode"),
        ("tests/test_e2e.py::TestCopilotLaunch::test_a", "copilot"),
        ("tests/test_e2e.py::TestPiLaunch::test_a", "pi"),
        ("tests/test_e2e.py::test_no_class", "gateway"),
        ("tests/test_e2e.py::TestUnknownLaunchClass::test_a", "gateway"),
    ],
)  # fmt: skip
def test_e2e_groups_follow_ci_ymls_launch_lanes(test_id, group):
    assert flaky_plan.e2e_group(test_id)[0] == group
    # The npm package matches the lane ci.yml's e2e-shards installs for that group.
    assert (
        flaky_plan.e2e_group(test_id)[2]
        == {
            "claude": "@anthropic-ai/claude-code",
            "codex": "@openai/codex",
            "gemini": "@google/gemini-cli",
            "opencode": "opencode-ai@1",
            "copilot": "@github/copilot@1.0.91",
            "pi": "@earendil-works/pi-coding-agent",
            "gateway": "",
        }[group]
    )


def test_cowork_legs_keep_only_legs_with_a_quarantined_check():
    legs = flaky_plan.cowork_legs(
        [
            "cowork::windows::anthropic-relay::mcp",
            "cowork::macos::databricks-oss::file",
            "cowork::staging::anthropic::inference-skill",
        ]
    )
    assert [source["id"] for source in legs["windows"]] == ["anthropic-relay"]
    assert [source["id"] for source in legs["macos"]] == ["databricks-oss"]
    assert [check["id"] for check in legs["staging"]] == ["inference-skill"]
    # A leg keeps its full check set: the checks share one configured Desktop session.
    assert legs["macos"][0]["checks"] == ["file"]


def test_cowork_legs_empty_when_nothing_is_quarantined():
    legs = flaky_plan.cowork_legs([])
    assert legs == {"windows": [], "macos": [], "staging": []}


def _run_plan(tmp_path, tests, monkeypatch):
    listing = tmp_path / "quarantine.json"
    listing.write_text(json.dumps({"tests": tests}))
    output = tmp_path / "github-output"
    output.write_text("")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    plan_dir = tmp_path / "plan"
    result = subprocess.run(
        [sys.executable, "scripts/flaky_plan.py", str(listing), "--plan-dir", str(plan_dir)],
        capture_output=True, text=True, cwd=REPO_ROOT, check=False,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    entries = dict(re.findall(r"(?ms)^([a-z0-9_]+)<<EOF\n(.*?)\nEOF$", output.read_text()))
    return entries, plan_dir, result.stdout


def test_main_writes_lane_outputs_and_id_files(tmp_path, monkeypatch):
    entries, plan_dir, stdout = _run_plan(
        tmp_path,
        [
            _entry("tests/test_cli.py::test_a"),
            _entry("tests/test_e2e.py::TestPiLaunch::test_b"),
            _entry("tests/integration/test_installation.py::test_i"),
        ],
        monkeypatch,
    )
    assert json.loads(entries["unit_matrix"]) == ["ubuntu-latest", "windows-latest"]
    assert entries["unit_count"] == "1"
    assert json.loads(entries["e2e_matrix"]) == [
        {"os": "ubuntu-latest", "group": "pi", "agent": "pi", "package": "@earendil-works/pi-coding-agent"},
        {"os": "windows-latest", "group": "pi", "agent": "pi", "package": "@earendil-works/pi-coding-agent"},
    ]  # fmt: skip
    assert json.loads(entries["unrouted"]) == ["tests/integration/test_installation.py::test_i"]
    assert (plan_dir / "unit-ids.txt").read_text() == "tests/test_cli.py::test_a\n"
    assert (plan_dir / "e2e-pi-ids.txt").read_text() == "tests/test_e2e.py::TestPiLaunch::test_b\n"
    # The claude-mod id files exist even when the lane is skipped, so the workflow
    # never downloads a file that was never written.
    assert (plan_dir / "claude-mod-managed-ids.txt").read_text() == ""
    assert "unrouted" in stdout


def test_main_with_an_empty_list_skips_every_lane(tmp_path, monkeypatch):
    entries, plan_dir, _stdout = _run_plan(tmp_path, [], monkeypatch)
    for name in ("unit", "e2e", "claude_mod", "cowork_windows", "cowork_macos", "cowork_staging"):
        assert entries[f"{name}_count"] == "0", name
    assert json.loads(entries["unit_matrix"]) == []
    assert json.loads(entries["cowork_windows_matrix"]) == []


def test_main_fails_loudly_without_a_list(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "github-output"))
    result = subprocess.run(
        [sys.executable, "scripts/flaky_plan.py", str(tmp_path / "absent.json"),
         "--plan-dir", str(tmp_path / "plan")],
        capture_output=True, text=True, cwd=REPO_ROOT, check=False,
    )  # fmt: skip
    assert result.returncode != 0
    assert "cannot read the quarantine list" in result.stderr


# --- The Cowork leg tables mirror integration.yml's matrices -------------------------------


def _matrix_entries(job_id: str) -> list[dict[str, str]]:
    job = INTEGRATION.read_text().split(f"\n  {job_id}:\n", 1)[1]
    # The matrix block sits between the job's `strategy:` and the next top-level key.
    strategy = job.split("\n    strategy:\n", 1)[1]
    matrix = re.split(r"(?m)^    [a-z_]+:", strategy)[0]
    entries: list[dict[str, str]] = []
    for block in re.split(r"(?m)^          - id: ", matrix)[1:]:
        lines = block.splitlines()
        entry = {"id": lines[0].strip()}
        for line in lines[1:]:
            match = re.match(r"^            ([a-z_]+): (.*)$", line)
            if match:
                entry[match.group(1)] = match.group(2)
        entries.append(entry)
    assert entries, job_id
    return entries


def _normalize(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_normalize(item) for item in value) + "]"
    return str(value)


@pytest.mark.parametrize(
    ("job_id", "table"),
    [
        ("cowork-inference-windows", flaky_plan.COWORK_WINDOWS_SOURCES),
        ("cowork-inference-macos", flaky_plan.COWORK_MACOS_SOURCES),
        ("cowork-inference-staging", flaky_plan.COWORK_STAGING_CHECKS),
    ],
)  # fmt: skip
def test_cowork_tables_mirror_integration_yml(job_id, table):
    """The planner's leg tables must stay in lockstep with the Cowork matrices: a leg
    missing here never runs its quarantined checks, and a leg added there without a
    table entry is invisible to the Scheduled Flaky Test Runs workflow."""
    entries = _matrix_entries(job_id)
    assert len(entries) == len(table), job_id
    for entry, source in zip(entries, table, strict=True):
        for key, value in source.items():
            assert key in entry, (job_id, key)
            assert _normalize(value) == entry[key].strip("'\""), (job_id, key, value)
