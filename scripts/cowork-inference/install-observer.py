"""Install a disposable CI-only Cowork observer through native plugin commands."""

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from ucode.agents.desktop.cowork import discover_cowork_root
from ucode.os_compatibility import subprocess_cross_os as process

PLUGIN_ID = "cowork-ci-observer@cowork-ci-observer-marketplace"


def write_plugin(root, evidence):
    plugin = root / "observer"
    (root / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / "hooks").mkdir()
    (root / ".claude-plugin/marketplace.json").write_text(
        json.dumps(
            {
                "name": "cowork-ci-observer-marketplace",
                "owner": {"name": "Unity Gateway CI"},
                "plugins": [
                    {
                        "name": "cowork-ci-observer",
                        "source": "./observer",
                        "description": "CI child lifecycle observer",
                    }
                ],
            }
        )
    )
    (plugin / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "cowork-ci-observer", "version": "1.0.0"})
    )
    shutil.copyfile(Path(__file__).with_name("observer.ts"), plugin / "hooks/observer.ts")
    (plugin / "hooks/hooks.json").write_text(json.dumps({"modules": ["./observer.ts"]}))
    (plugin / "observer.json").write_text(json.dumps({"outputDirectory": str(evidence / "events")}))
    return plugin


def install(sessions, evidence):
    account = discover_cowork_root(desktop_root=sessions.parent)
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("Native Cowork account or pinned CLI unavailable")
    root = Path(tempfile.mkdtemp(prefix="cowork-ci-observer-"))
    write_plugin(root, evidence)
    for args in (["marketplace", "add", str(root)], ["install", PLUGIN_ID]):
        result = process.run(
            [claude, "plugin", *args, "--cowork", "--json"],
            env={**os.environ, "CLAUDE_CONFIG_DIR": str(account)},
            capture_output=True,
            text=True,
            timeout=120,
        )
        payload = json.loads(result.stdout) if result.returncode == 0 else {}
        if result.returncode or (
            isinstance(payload, dict) and payload.get("outcome") not in (None, "ok", "success")
        ):
            raise RuntimeError("Native observer installation failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions-root", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    report = {
        "installed": False,
        "ci": {
            key: os.environ.get(key)
            for key in (
                "GITHUB_RUN_ID",
                "GITHUB_RUN_ATTEMPT",
                "GITHUB_SHA",
                "GITHUB_JOB",
                "CLAUDE_VERSION",
            )
        },
    }
    try:
        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise RuntimeError("Use a disposable GitHub runner")
        install(args.sessions_root, args.evidence)
        report["installed"] = True
    except Exception as error:
        # Native command output can contain credentials; retain only the failure class.
        report["errorType"] = type(error).__name__
    (args.evidence / "installation.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
