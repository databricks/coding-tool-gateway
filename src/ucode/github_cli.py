"""Finding the GitHub CLI (``gh``), which signs the GitHub Copilot app's relayed seat models in.

An app started from the Dock, Start menu or a desktop launcher gets a minimal PATH, so ug looks in
gh's standard install folders too and records the absolute path of the newest gh it finds.
"""

from __future__ import annotations

import functools
import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

from ucode.managed_files import OS, current_os
from ucode.os_compatibility import subprocess_cross_os

# The first gh with several accounts per host and `gh auth token --user`.
MIN_VERSION = (2, 40, 0)
_VERSION = re.compile(r"gh version (\d+)\.(\d+)\.(\d+)")


def standard_dirs(os_: OS | None = None, env: Mapping[str, str] | None = None) -> list[str]:
    """gh's standard install folders on ``os_``, whether or not they exist."""
    os_ = os_ or current_os()
    if env is None:
        env = os.environ
    home = Path(env.get("HOME") or env.get("USERPROFILE") or Path.home())
    if os_ is OS.MACOS:
        return ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", str(home / ".local/bin")]
    if os_ is OS.WINDOWS:
        dirs = []
        for name, *parts in (
            ("ProgramFiles", "GitHub CLI"),
            ("ProgramFiles(x86)", "GitHub CLI"),
            ("LOCALAPPDATA", "Programs", "GitHub CLI"),
            ("LOCALAPPDATA", "Microsoft", "WinGet", "Links"),
            ("ProgramData", "chocolatey", "bin"),
        ):
            if base := env.get(name):
                dirs.append(os.path.join(base, *parts))
        dirs.append(os.path.join(env.get("SCOOP") or str(home / "scoop"), "shims"))
        return dirs
    return [
        "/usr/bin",
        "/usr/local/bin",
        "/snap/bin",
        str(home / ".local/bin"),
        "/home/linuxbrew/.linuxbrew/bin",
        str(home / ".linuxbrew/bin"),
    ]


def install_hint(os_: OS | None = None) -> str:
    """How to install gh on ``os_``, as the end of "... isn't installed."."""
    os_ = os_ or current_os()
    if os_ is OS.MACOS:
        return "Install it with `brew install gh`"
    if os_ is OS.WINDOWS:
        return "Install it with `winget install --id GitHub.cli`"
    return "Install it from https://cli.github.com"


def _executable_name() -> str:
    return "gh.exe" if current_os() is OS.WINDOWS else "gh"


def _candidates() -> list[str]:
    name = _executable_name()
    dirs = [*os.environ.get("PATH", "").split(os.pathsep), *standard_dirs()]
    found: list[str] = []
    seen: set[str] = set()
    for directory in dirs:
        if not directory:
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            continue
        real = os.path.realpath(path)
        if real not in seen:
            seen.add(real)
            found.append(os.path.abspath(path))
    return found


def version(path: str) -> tuple[int, int, int] | None:
    try:
        done = subprocess_cross_os.run(
            [path, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION.search(done.stdout or "")
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


@functools.cache
def find() -> tuple[str, tuple[int, int, int] | None] | None:
    """The gh to use and its version: the newest one at least :data:`MIN_VERSION`, else the
    newest one found (too old to pick an account), else None."""
    found = [(path, version(path)) for path in _candidates()]
    if not found:
        return None
    found.sort(key=lambda item: item[1] or (-1, -1, -1), reverse=True)
    return found[0]


def path() -> str | None:
    found = find()
    return found[0] if found else None
