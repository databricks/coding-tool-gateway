"""Map the Cowork desktop lanes onto the flaky-test quarantine list.

The Cowork lanes drive Claude Desktop through UI automation, not pytest, so the
tests/quarantine.py plugin never sees them. CI passes this script one
`<output>=<test_id>` pair per quarantinable check; it reads the same quarantine.json
artifact the plugin does and appends a `true`/`false` flag per output to GITHUB_OUTPUT,
so a quarantined check still runs (its evidence still uploads) but its assert step
cannot fail the job through continue-on-error. A missing or malformed file
quarantines nothing, and scheduled runs treat every check as unquarantined: they are
the recovery lane that keeps the automation's un-quarantine decisions honest
(docs/flaky-test-quarantine.md).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REASON_DEFAULT = "no reason recorded"


def quarantine_path() -> str | None:
    """Same lookup as the pytest plugin: UG_QUARANTINE_FILE, else the CI artifact."""
    explicit = os.environ.get("UG_QUARANTINE_FILE")
    if explicit:
        return explicit
    temp = os.environ.get("RUNNER_TEMP")
    return str(Path(temp) / "quarantine" / "quarantine.json") if temp else None


def load_quarantine(path: str | None) -> dict[str, str]:
    """Map test_id -> reason. Any problem with the file yields an empty mapping.

    Deliberately a copy of the plugin's loader in tests/quarantine.py: importing that
    module would pull pytest into the Cowork runners' bare setup-python environment.
    """
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {
            entry["test_id"]: str(entry.get("reason") or REASON_DEFAULT) for entry in data["tests"]
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def main(argv: list[str]) -> int:
    # Scheduled runs are the recovery lane; the automation reads their red builds to
    # decide when to un-quarantine, so they must never soften a check.
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        reasons: dict[str, str] = {}
    else:
        reasons = load_quarantine(quarantine_path())
    lines = []
    for pair in argv:
        output, separator, test_id = pair.partition("=")
        if not separator or not output or not test_id:
            raise SystemExit(f"expected <output>=<test_id>, got {pair!r}")
        reason = reasons.get(test_id)
        if reason is not None:
            print(f"::warning::Cowork check quarantined: {test_id} ({reason})")
        lines.append(f"{output}={'true' if reason is not None else 'false'}")
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
