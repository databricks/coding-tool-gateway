"""Opt-in live cloud lifecycle checks; runs installed ug, SSH and real models.

Usage: python tests/cloud_live.py --ug /path/to/ug --profile PROFILE \
    --claude-model MODEL --codex-model MODEL --output DIR
Requires a Sandbox-capable Databricks CLI (v1.29.0 or newer) and an authenticated profile.
Creates billable Sandboxes. Deletes only Sandboxes this driver created or found under the
launcher's name prefix during a call. Evidence stays local and is written even on failure.
"""

import argparse
import json
import re
import secrets
import subprocess
import time
from pathlib import Path

from ucode.cloud import SANDBOX_ID_RE, sandbox_id

STDERR_SANDBOX_RE = rf"Sandbox: ({SANDBOX_ID_RE.pattern})"
# The launcher's timeout error names the unique create name (N1); it is the only safe way to
# claim a Sandbox this run created but never reported an ID for.
NAMED_TIMEOUT_RE = re.compile(r"no Sandbox named (\S+) is visible")


def _sandboxes(profile: str) -> dict[str, str]:
    """Live Sandboxes in the profile's workspace, as {ID: display name}."""
    result = subprocess.run(
        ["databricks", "sandbox", "list", "--json", "-p", profile],
        text=True,
        capture_output=True,
        timeout=60,
        check=True,
    )
    rows = json.loads(result.stdout) or []
    found = {}
    for row in rows:
        identifier = sandbox_id(row)
        if identifier:
            found[identifier] = row.get("display_name", "")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ug", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--claude-model", required=True)
    parser.add_argument("--codex-model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    owned: set[str] = set()

    def call(name, argv, expected=0, timeout=360):
        started = time.monotonic()
        try:
            result = subprocess.run(argv, text=True, capture_output=True, timeout=timeout)
            code, stdout, stderr, error = result.returncode, result.stdout, result.stderr, None
        except subprocess.TimeoutExpired as exc:
            code, error = None, f"timed out after {timeout} seconds"
            stdout = (
                (exc.stdout or b"").decode(errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            stderr = (
                (exc.stderr or b"").decode(errors="replace")
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or "")
            )
        record = {
            "name": name,
            "command": argv,
            "exit_code": code,
            "error": error,
            "seconds": round(time.monotonic() - started, 2),
            "stdout": stdout,
            "stderr": stderr,
        }
        records.append(record)
        (args.output / f"{name}.json").write_text(json.dumps(record, indent=2))
        for sid in re.findall(STDERR_SANDBOX_RE, stderr):
            # Only a launch that selected no Sandbox created these; --id/--sandbox runs reuse.
            if "--sandbox" not in argv and "--id" not in argv:
                owned.add(sid)
        print(f"{name}: exit {code}, {record['seconds']}s", flush=True)
        if expected is not None:
            assert code == expected and error is None, f"{name}: {(stderr or error or '')[-2000:]}"
        return record

    base = [args.ug, "cloud", "--profile", args.profile]
    prompts = {}
    variants = {}
    for agent in ("claude", "codex"):
        # The operands are printed in the prompt, but the answer is only in the computation.
        a, b = secrets.randbelow(900) + 100, secrets.randbelow(900) + 100
        expected = str(60 * a + b)
        prompts[agent] = (
            f"Use Python to compute sum([10,20,30]) * {a} + {b}. "
            "Reply with only the result as ANSWER=<number>."
        )
        variants[agent] = {"expected": expected}
    variants["claude"]["tail"] = [
        "claude",
        "--disable-smart-routing",
        "--model",
        args.claude_model,
        "-p",
        prompts["claude"],
        "--allowedTools",
        "Bash",
    ]
    variants["codex"]["tail"] = [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "--model",
        args.codex_model,
        prompts["codex"],
    ]

    def answered(record, expected):
        assert record["stdout"] and f"ANSWER={expected}" in record["stdout"], (
            f"missing computed ANSWER={expected}: {record['stdout'][-500:]}"
        )

    try:
        call("help", [args.ug, "cloud", "--help"])
        for agent, variant in variants.items():
            record = call(f"new-{agent}", [*base, *variant["tail"]], expected=None)
            # A timed-out create may still be finishing under its unique name. Claim a Sandbox
            # only when this run's own output named it; never claim an arbitrary new ug-cloud*
            # Sandbox, which may belong to a concurrent run.
            for name in NAMED_TIMEOUT_RE.findall(record["stderr"]):
                for sid, display in _sandboxes(args.profile).items():
                    if display == name:
                        owned.add(sid)
            if record["exit_code"] != 0:
                raise AssertionError(
                    f"new-{agent} exited {record['exit_code']}: {record['stderr'][-1000:]}"
                )
            answered(record, variant["expected"])
            sid = re.search(STDERR_SANDBOX_RE, record["stderr"])[1]
            assert f"Deleted Sandbox {sid}." in record["stderr"]
            assert sid not in _sandboxes(args.profile)
            owned.discard(sid)
        created = call(
            "create-reuse",
            [
                "databricks",
                "sandbox",
                "create",
                "--name",
                "ug-cloud-live-test",
                "--json",
                "-p",
                args.profile,
            ],
        )
        sid = sandbox_id(json.loads(created["stdout"]))
        assert sid, "create returned no Sandbox name"
        owned.add(sid)
        for agent, variant in variants.items():
            record = call(f"reuse-{agent}", [*base, "--id", sid, *variant["tail"]], expected=None)
            if record["exit_code"] != 0:
                raise AssertionError(f"reuse-{agent} exited {record['exit_code']}")
            answered(record, variant["expected"])
            assert sid in _sandboxes(args.profile)
        failure = call(
            "task-failure-cleanup",
            [*base, "claude", "--cloud-test-invalid-flag", "-p", "Reply OK"],
            expected=None,
        )
        assert failure["exit_code"] not in (0, None)
        failed_sid = re.search(STDERR_SANDBOX_RE, failure["stderr"])[1]
        assert f"Deleted Sandbox {failed_sid}." in failure["stderr"]
        assert failed_sid not in _sandboxes(args.profile)
        owned.discard(failed_sid)
        call("delete-reuse", [*base, "delete", sid, "--yes"])
        assert sid not in _sandboxes(args.profile)
        owned.discard(sid)
    finally:
        for sid in sorted(owned):
            try:
                call(
                    f"cleanup-{sid}",
                    ["databricks", "sandbox", "delete", sid, "--auto-approve", "-p", args.profile],
                )
            except (AssertionError, subprocess.SubprocessError, OSError) as exc:
                # Keep deleting the remaining Sandboxes; the summary lists this one for manual cleanup.
                print(f"cleanup failed for {sid}: {exc}", flush=True)
        (args.output / "summary.json").write_text(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
