"""Finding the GitHub CLI for the GitHub Copilot app's relayed seat models."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

from ucode import github_cli
from ucode.managed_files import OS


@pytest.fixture(autouse=True)
def _fresh():
    github_cli.find.cache_clear()
    yield
    github_cli.find.cache_clear()


def test_standard_dirs_cover_each_os_package_manager():
    env = {
        "HOME": "/home/u",
        "USERPROFILE": r"C:\Users\u",
        "ProgramFiles": r"C:\Program Files",
        "LOCALAPPDATA": r"C:\Users\u\AppData\Local",
    }

    assert github_cli.standard_dirs(OS.MACOS, env)[:2] == ["/opt/homebrew/bin", "/usr/local/bin"]
    linux = github_cli.standard_dirs(OS.LINUX, env)
    for directory in ("/usr/bin", "/usr/local/bin", "/snap/bin", "/home/linuxbrew/.linuxbrew/bin"):
        assert directory in linux
    windows = github_cli.standard_dirs(OS.WINDOWS, env)
    assert os.path.join(r"C:\Program Files", "GitHub CLI") in windows
    assert os.path.join(r"C:\Users\u\AppData\Local", "Microsoft", "WinGet", "Links") in windows
    assert any(directory.endswith("shims") for directory in windows)


def test_install_hints_name_the_os_installer():
    assert github_cli.install_hint(OS.MACOS) == "Install it with `brew install gh`"
    assert github_cli.install_hint(OS.WINDOWS) == "Install it with `winget install --id GitHub.cli`"
    assert github_cli.install_hint(OS.LINUX) == "Install it from https://cli.github.com"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX executables")
def test_find_prefers_the_newest_gh_in_path_or_the_standard_dirs(tmp_path, monkeypatch):
    versions = {}
    for name, version in (("old", "2.35.0"), ("new", "2.99.0"), ("brew", "2.60.1")):
        directory = tmp_path / name
        directory.mkdir()
        gh = directory / "gh"
        gh.write_text("")
        gh.chmod(0o755)
        versions[str(gh)] = version
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "old"), str(tmp_path / "brew")]))
    monkeypatch.setattr(github_cli, "standard_dirs", lambda: [str(tmp_path / "new")])

    def run(argv, **kwargs):
        return SimpleNamespace(stdout=f"gh version {versions[argv[0]]} (2026-09-01)\n")

    monkeypatch.setattr(github_cli.subprocess_cross_os, "run", run)

    assert github_cli.find() == (str(tmp_path / "new" / "gh"), (2, 99, 0))
    assert github_cli.path() == str(tmp_path / "new" / "gh")


def test_find_returns_none_without_any_gh(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(github_cli, "standard_dirs", lambda: [])

    assert github_cli.find() is None
    assert github_cli.path() is None
