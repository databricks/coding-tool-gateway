"""User-owned Desktop opt-in prototype; forward the production hook result unchanged.

This adapter is test input, not a hook installed by ``ug configure``.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def without_routing_environment(environment: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in environment.items()
        if not key.startswith(("ENABLE_SMART_ROUT", "ENABLE_SUBAGENT_MODEL", "UCODE_SMART_ROUTER"))
        and key not in {"SMART_ROUTER_CONFIG_VERSION", "UCODE_SESSION_ENV_FILE"}
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--enabled", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    assert command and Path(command[0]).is_absolute(), "Pin the installed ug executable"
    payload = sys.stdin.buffer.read()
    environment = without_routing_environment(dict(os.environ))
    if args.enabled:
        environment["SMART_ROUTER_CONFIG_VERSION"] = "subagent_only_v1"
    result = subprocess.run(
        command,
        input=payload,
        capture_output=True,
        env=environment,
        timeout=40,
        check=False,
    )
    with args.evidence.open("a", encoding="utf-8") as output:
        output.write(
            json.dumps(
                {
                    "input": json.loads(payload),
                    "output": json.loads(result.stdout) if result.stdout.strip() else None,
                    "returncode": result.returncode,
                    "explicit_opt_in": args.enabled,
                }
            )
            + "\n"
        )
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
