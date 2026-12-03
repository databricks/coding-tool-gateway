"""Skip tests listed in the CI quarantine file (UG_QUARANTINE_FILE), failing open.

Quarantined tests are marked skip, not deselected, so every collected case still appears exactly
once in the shard JUnit that scripts/unit_test_times.py checks. The scheduled CI run does not set
UG_QUARANTINE_FILE, so quarantined tests keep running there. See docs/flaky-test-quarantine.md.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

REASON_PREFIX = "quarantined (flaky)"


def canonical_test_id(item: pytest.Item, root: Path) -> str:
    """Repo-relative posix path + node tail; identical on every runner regardless of rootdir."""
    tail = item.nodeid.split("::", 1)[1] if "::" in item.nodeid else ""
    try:
        path = Path(str(item.path)).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        path = item.nodeid.split("::", 1)[0].replace("\\", "/")
    return f"{path}::{tail}" if tail else path


def load_quarantine(path: str | None) -> dict[str, str]:
    """Map test_id -> reason. Any problem with the file yields an empty mapping."""
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {
            entry["test_id"]: str(entry.get("reason") or "no reason recorded")
            for entry in data["tests"]
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def pytest_collection_modifyitems(config, items):
    quarantined = load_quarantine(os.environ.get("UG_QUARANTINE_FILE"))
    if not quarantined:
        return
    root = Path(str(config.rootpath))
    for item in items:
        reason = quarantined.get(canonical_test_id(item, root))
        if reason is not None:
            item.add_marker(pytest.mark.skip(reason=f"{REASON_PREFIX}: {reason}"))


def pytest_terminal_summary(terminalreporter):
    skipped = [
        report
        for report in terminalreporter.stats.get("skipped", [])
        if isinstance(report.longrepr, tuple) and REASON_PREFIX in str(report.longrepr[2])
    ]
    if skipped:
        terminalreporter.write_line(f"quarantine: skipped {len(skipped)} quarantined test(s)")
        for report in skipped:
            terminalreporter.write_line(f"  {report.nodeid}")
