"""Map the Cowork desktop lanes onto the flaky-test quarantine list.

The Cowork lanes drive Claude Desktop through UI automation, not pytest, so the
tests/quarantine.py plugin never sees them. CI passes this script one
`<output>=<test_id>` pair per quarantinable check; it reads the same quarantine.json
artifact the plugin does and appends a `true`/`false` flag per output to GITHUB_OUTPUT,
so a quarantined check still runs (its evidence still uploads) but its assert step
cannot fail the job through continue-on-error. Every event type softens alike: the
recovery lane that keeps the automation's un-quarantine decisions honest is the
Scheduled Flaky Test Runs workflow, which runs quarantined checks unsoftened in its
own lanes (docs/flaky-test-quarantine.md).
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
    reasons = load_quarantine(quarantine_path())
    lines = []
    for pair in argv:
        output, separator, ids = pair.partition("=")
        # A `+`-joined id list makes one any-of flag (the strict-mode routing bootstrap:
        # true when either routing check of the leg is quarantined).
        test_ids = ids.split("+") if ids else []
        if not separator or not output or not test_ids or not all(test_ids):
            raise SystemExit(f"expected <output>=<test_id>[+<test_id>...], got {pair!r}")
        matches = [(test_id, reasons[test_id]) for test_id in test_ids if test_id in reasons]
        for test_id, reason in matches:
            print(f"::warning::Cowork check quarantined: {test_id} ({reason})")
        lines.append(f"{output}={'true' if matches else 'false'}")
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
