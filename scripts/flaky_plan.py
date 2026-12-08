"""Plan the Scheduled Flaky Test Runs workflow from the active quarantine list.

The workflow's fetch job writes quarantine.json (test ids plus each row's failing lanes);
this script turns it into the workflow's inputs: the pytest node ids each suite lane runs
and, for the Cowork desktop lanes, the matrix legs with at least one quarantined check.
A Cowork leg keeps its full check set — a leg's checks share one configured Desktop
session whose journeys depend on each other — and every assert step runs without
continue-on-error, so failures are real step failures.

The Cowork leg tables mirror the matrices of the Cowork jobs in
.github/workflows/integration.yml; tests/test_flaky_plan.py pins the two together.
Suite routing follows each pytest id's path prefix, mirroring the lane that normally
runs it (docs/flaky-test-quarantine.md). The integration and CUJ lanes select cases by
marker, not id, so ids under tests/integration/ and tests/e2e_cuj/ are reported as
unrouted: the automation treats a no-show as UNKNOWN rather than a pass.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# e2e-shards in .github/workflows/ci.yml routes tests/test_e2e.py by class; gateway is the
# residue that needs no agent CLI.
E2E_CLASSES: dict[str, tuple[str, str]] = {
    "TestClaudeLaunch": ("claude", "@anthropic-ai/claude-code"),
    "TestConfigureSubset": ("claude", "@anthropic-ai/claude-code"),
    "TestCodexLaunch": ("codex", "@openai/codex"),
    "TestGeminiLaunch": ("gemini", "@google/gemini-cli"),
    "TestGeminiFreshInstall": ("gemini", "@google/gemini-cli"),
    "TestGeminiAuthRecovery": ("gemini", "@google/gemini-cli"),
    "TestOpencodeLaunch": ("opencode", "opencode-ai@1"),
    "TestCopilotLaunch": ("copilot", "@github/copilot@1.0.91"),
    "TestPiLaunch": ("pi", "@earendil-works/pi-coding-agent"),
}
E2E_OS = ["ubuntu-latest", "windows-latest"]
UNIT_OS = ["ubuntu-latest", "windows-latest"]
# claude-mod runs the native suite on two legs; test_cowork_display.py only runs managed.
COWORK_DISPLAY_TEST = "tests/native_claude/test_cowork_display.py"

# The Cowork matrices of .github/workflows/integration.yml, mirrored here so the planner
# can emit only the legs that have a quarantined check.
COWORK_WINDOWS_SOURCES = [
    {
        "id": "databricks",
        "name": "Databricks Hosted",
        "provider": "",
        "model": "system.ai.claude-haiku-4-5",
        "relay": False,
    },
    {
        "id": "anthropic-relay",
        "name": "Anthropic relay MPS",
        "provider": "main.ucode.ci_e2e_anthropic_relay_mps",
        "model": "claude-haiku-4-5-20251001",
        "relay": True,
    },
]
COWORK_MACOS_SOURCES = [
    {
        "id": "databricks",
        "name": "Databricks Hosted",
        "provider": "",
        "model": "system.ai.claude-haiku-4-5",
        "relay": False,
        "checks": ["file", "skill", "mcp", "routing-on", "routing-off"],
        "timeout": 200,
    },
    {
        "id": "anthropic-relay",
        "name": "Anthropic relay MPS",
        "provider": "main.ucode.ci_e2e_anthropic_relay_mps",
        "model": "claude-haiku-4-5-20251001",
        "relay": True,
        "checks": ["file", "skill", "mcp"],
        "timeout": 125,
    },
    {
        "id": "databricks-gpt",
        "name": "Databricks Hosted GPT",
        "provider": "",
        "model": "system.ai.gpt-6-luna",
        "relay": False,
        "checks": ["file"],
        "timeout": 80,
    },
    {
        "id": "databricks-oss",
        "name": "Databricks Hosted OSS",
        "provider": "",
        "model": "system.ai.glm-5-3-flash",
        "relay": False,
        "checks": ["file"],
        "timeout": 80,
    },
]
COWORK_STAGING_CHECKS = [
    {
        "id": "inference-skill",
        "name": "Inference and skill",
        "task": "skill",
        "task_name": "skill execution",
    },
    {"id": "file", "name": "File read", "task": "file", "task_name": "file read"},
    {"id": "mcp", "name": "MCP web search", "task": "mcp", "task_name": "MCP web search"},
]


def load_tests(path: Path) -> list[dict[str, object]]:
    """The quarantine.json artifact the fetch job wrote; absent or corrupt is fatal here —
    the workflow already failed closed on a bad fetch, so a missing file at plan time
    means the artifact flow broke and must not look like an empty list."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data["tests"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(
            f"flaky-plan: cannot read the quarantine list at {path}: "
            f"{type(error).__name__}: {error}"
        ) from None


def e2e_group(test_id: str) -> tuple[str, str, str] | None:
    """(group, agent binary, npm package) for one tests/test_e2e.py id, else None."""
    if not test_id.startswith("tests/test_e2e.py"):
        return None
    tail = test_id.split("::", 1)[1] if "::" in test_id else ""
    test_class = tail.split("::", 1)[0] if "::" in tail else ""
    group, package = E2E_CLASSES.get(test_class, ("gateway", ""))
    return group, group, package


def route_tests(tests: list[dict[str, object]]) -> dict[str, object]:
    """Split the quarantined ids into the lanes that can run them."""
    routed: dict[str, object] = {
        "unit": [],
        "e2e": {},
        "claude_mod": [],
        "claude_mod_managed_only": [],
        "cowork": [],
        "unrouted": [],
    }
    for entry in tests:
        test_id = str(entry["test_id"])
        if test_id.startswith("cowork::"):
            routed["cowork"].append(test_id)
            continue
        match = e2e_group(test_id)
        if match is not None:
            group = match[0]
            routed["e2e"].setdefault(group, []).append(test_id)
            continue
        if test_id.startswith("tests/native_claude/"):
            (
                routed["claude_mod_managed_only"]
                if test_id.startswith(COWORK_DISPLAY_TEST)
                else routed["claude_mod"]
            ).append(test_id)
            continue
        # The integration and CUJ lanes select cases by marker, not id; an id alone
        # cannot name the lane, so those stay unrouted (UNKNOWN for recovery).
        if test_id.startswith("tests/integration/") or test_id.startswith("tests/e2e_cuj/"):
            routed["unrouted"].append(test_id)
            continue
        if test_id.startswith("tests/"):
            routed["unit"].append(test_id)
            continue
        routed["unrouted"].append(test_id)
    return routed


def cowork_legs(cowork_ids: list[str]) -> dict[str, list[dict[str, object]]]:
    """The matrix legs with at least one quarantined check, per Cowork lane.

    A leg keeps its full check set: a leg's checks share one configured Desktop
    session, and the recovery rules need every lane of a row covered, not only the
    checks that failed when it was quarantined."""
    quarantined = set(cowork_ids)
    legs: dict[str, list[dict[str, object]]] = {
        "windows": [],
        "macos": [],
        "staging": [],
    }
    for source in COWORK_WINDOWS_SOURCES:
        prefix = f"cowork::windows::{source['id']}::"
        if any(test_id.startswith(prefix) for test_id in quarantined):
            legs["windows"].append(source)
    for source in COWORK_MACOS_SOURCES:
        prefix = f"cowork::macos::{source['id']}::"
        if any(test_id.startswith(prefix) for test_id in quarantined):
            legs["macos"].append(source)
    for check in COWORK_STAGING_CHECKS:
        if f"cowork::staging::anthropic::{check['id']}" in quarantined:
            legs["staging"].append(check)
    return legs


def _write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as output:
            output.write(f"{name}<<EOF\n{value}\nEOF\n")


def _write_ids(plan_dir: Path, name: str, ids: list[str]) -> None:
    (plan_dir / name).write_text("".join(f"{test_id}\n" for test_id in ids), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quarantine", help="quarantine.json written by the fetch job")
    parser.add_argument(
        "--plan-dir", default="flaky-plan", help="directory for the per-lane id files artifact"
    )
    args = parser.parse_args(argv)
    plan_dir = Path(args.plan_dir)
    plan_dir.mkdir(parents=True, exist_ok=True)

    tests = load_tests(Path(args.quarantine))
    routed = route_tests(tests)
    legs = cowork_legs(routed["cowork"])

    e2e: dict[str, list[str]] = routed["e2e"]  # type: ignore[assignment]
    e2e_matrix = [
        {"os": os_name, "group": group, "agent": group, "package": package}
        for group in sorted(e2e)
        for package in [e2e_group(e2e[group][0])[2]]  # type: ignore[index]
        for os_name in E2E_OS
    ]
    for group, ids in sorted(routed["e2e"].items()):
        _write_ids(plan_dir, f"e2e-{group}-ids.txt", sorted(ids))
    _write_ids(plan_dir, "unit-ids.txt", sorted(routed["unit"]))
    _write_ids(plan_dir, "claude-mod-unmanaged-ids.txt", sorted(routed["claude_mod"]))
    _write_ids(
        plan_dir,
        "claude-mod-managed-ids.txt",
        sorted(routed["claude_mod"] + routed["claude_mod_managed_only"]),
    )

    _write_output("unit_matrix", json.dumps(UNIT_OS if routed["unit"] else []))
    _write_output("unit_count", str(len(routed["unit"])))
    _write_output("e2e_matrix", json.dumps(e2e_matrix))
    _write_output("e2e_count", str(len(e2e_matrix)))
    _write_output(
        "claude_mod_count", str(len(routed["claude_mod"]) + len(routed["claude_mod_managed_only"]))
    )
    _write_output("cowork_windows_matrix", json.dumps(legs["windows"]))
    _write_output("cowork_windows_count", str(len(legs["windows"])))
    _write_output("cowork_macos_matrix", json.dumps(legs["macos"]))
    _write_output("cowork_macos_count", str(len(legs["macos"])))
    _write_output("cowork_staging_matrix", json.dumps(legs["staging"]))
    _write_output("cowork_staging_count", str(len(legs["staging"])))
    _write_output("unrouted_count", str(len(routed["unrouted"])))
    _write_output("unrouted", json.dumps(sorted(routed["unrouted"])))

    summary = {
        "unit": sorted(routed["unit"]),
        "e2e": {group: sorted(ids) for group, ids in routed["e2e"].items()},
        "claude_mod": sorted(routed["claude_mod"] + routed["claude_mod_managed_only"]),
        "cowork": sorted(routed["cowork"]),
        "unrouted": sorted(routed["unrouted"]),
    }
    (plan_dir / "plan.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"flaky-plan: {len(tests)} quarantined test(s)")
    print(
        f"flaky-plan: unit={len(routed['unit'])} e2e-legs={len(e2e_matrix)} "
        f"claude-mod={len(summary['claude_mod'])} cowork={len(routed['cowork'])} "
        f"unrouted={len(routed['unrouted'])}"
    )
    for test_id in summary["unrouted"]:
        print(f"flaky-plan: unrouted (no lane can be derived from the id): {test_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
