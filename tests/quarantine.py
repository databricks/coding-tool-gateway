"""Skip tests listed in the CI quarantine file, failing open.

Quarantined tests are marked skip, not deselected, so every collected case still appears exactly
once in JUnit reports that count cases. The file is UG_QUARANTINE_FILE, else the artifact the
`quarantine-list` CI job downloads to $RUNNER_TEMP/quarantine/. Every run type applies the
list; quarantined tests run for real only in the Scheduled Flaky Test Runs workflow, which sets
UG_QUARANTINE_ONLY to invert the plugin: everything not quarantined is deselected and the
quarantined cases run without skip markers, producing real PASS/FAIL outcomes. Every pytest
root loads this module: the root conftest.py, tests/integration/conftest.py and
tests/e2e_cuj/conftest.py.
See docs/flaky-test-quarantine.md.
"""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path

import pytest

REASON_PREFIX = "quarantined (flaky)"
ONLY_ENV = "UG_QUARANTINE_ONLY"


@functools.cache
def _root_for(directory: str) -> Path | None:
    """The checkout root for one directory: the nearest ancestor with pyproject.toml and tests/."""
    for parent in Path(directory).parents:
        if (parent / "pyproject.toml").is_file() and (parent / "tests").is_dir():
            return parent
    return None


def repo_root(path: Path) -> Path | None:
    """Cached per parent directory so collecting a full shard stats the ancestors once per
    directory, not once per collected test."""
    return _root_for(str(path.resolve().parent))


def canonical_test_id(item: pytest.Item) -> str:
    """Repo-relative posix path + node tail, whatever the pytest rootdir or confcutdir is."""
    tail = item.nodeid.split("::", 1)[1] if "::" in item.nodeid else ""
    path = Path(str(item.path))
    root = repo_root(path)
    if root is not None:
        relative = path.resolve().relative_to(root).as_posix()
    else:
        relative = item.nodeid.split("::", 1)[0].replace("\\", "/")
    return f"{relative}::{tail}" if tail else relative


def quarantine_path() -> str | None:
    explicit = os.environ.get("UG_QUARANTINE_FILE")
    if explicit:
        return explicit
    temp = os.environ.get("RUNNER_TEMP")
    return str(Path(temp) / "quarantine" / "quarantine.json") if temp else None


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
    quarantined = load_quarantine(quarantine_path())
    if os.environ.get(ONLY_ENV):
        # Inverted mode (Scheduled Flaky Test Runs): run exactly the quarantined cases
        # for real — no skip markers — and deselect everything else. An empty list runs
        # nothing, which pytest reports as "no tests ran" rather than a green full pass.
        kept = [item for item in items if canonical_test_id(item) in quarantined]
        deselected = [item for item in items if canonical_test_id(item) not in quarantined]
        items[:] = kept
        if deselected:
            config.hook.pytest_deselected(items=deselected)
        return
    if not quarantined:
        return
    for item in items:
        reason = quarantined.get(canonical_test_id(item))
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
