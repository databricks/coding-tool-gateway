"""Tests for ucode.telemetry."""

from __future__ import annotations

import re
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from unittest.mock import patch

import pytest

from ucode import telemetry


class TestUcodeVersion:
    def test_returns_installed_distribution_version(self):
        assert telemetry.ug_version() == version("unity-gateway")

    def test_missing_metadata_does_not_block_launch(self):
        with patch.object(telemetry, "version", side_effect=PackageNotFoundError):
            assert telemetry.ug_version.__wrapped__() == "unknown"


class TestAgentVersion:
    def setup_method(self):
        # The helper is @cache'd; clear between tests so each gets a clean run.
        telemetry.agent_version.cache_clear()

    def test_falls_back_when_binary_missing(self):
        assert telemetry.agent_version("definitely-not-a-real-binary-9f8a") == "unknown"

    def test_falls_back_on_timeout(self):
        with patch.object(
            subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="x", timeout=2),
        ):
            assert telemetry.agent_version("anything") == "unknown"

    def test_parses_claude_format(self):
        result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="2.1.136 (Claude Code)\n", stderr=""
        )
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("claude") == "2.1.136"

    def test_parses_codex_format(self):
        result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="codex-cli 0.123.0-alpha.8\n", stderr=""
        )
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("codex") == "0.123.0-alpha.8"

    def test_parses_gemini_format(self):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout="0.40.0\n", stderr="")
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("gemini") == "0.40.0"

    def test_parses_opencode_format(self):
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout="0.74.0\n", stderr="")
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("opencode") == "0.74.0"

    def test_parses_copilot_format(self):
        # Copilot prints a banner with the version embedded mid-line.
        stdout = "GitHub Copilot CLI 1.0.42-0.\nRun 'copilot update' to check for updates.\n"
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("copilot") == "1.0.42-0."

    def test_parses_pi_dev_build_format(self):
        result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="0.0.0-dev-202604280149\n", stderr=""
        )
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("pi") == "0.0.0-dev-202604280149"

    def test_falls_back_to_stderr_when_stdout_empty(self):
        result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr="my-tool 9.9.9\n"
        )
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("foo") == "9.9.9"

    def test_unknown_when_no_semver_in_output(self):
        result = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="hello world\n", stderr=""
        )
        with patch.object(subprocess, "run", return_value=result):
            assert telemetry.agent_version("foo") == "unknown"


class TestClientPlatform:
    def setup_method(self):
        telemetry.client_platform.cache_clear()

    def teardown_method(self):
        telemetry.client_platform.cache_clear()

    @staticmethod
    def _host(monkeypatch, platform_name, machine="x86_64", **probes):
        """Fake host; unset probes fail like a missing syscall would."""

        def missing(*_):
            raise OSError("unavailable")

        monkeypatch.setattr(sys, "platform", platform_name)
        monkeypatch.setattr(telemetry.platform, "machine", lambda: machine)
        for name in (
            "mac_ver",
            "win32_ver",
            "freedesktop_os_release",
        ):
            monkeypatch.setattr(telemetry.platform, name, probes.get(name, missing), raising=False)
        for name in ("_macos_translated", "_windows_native_arch"):
            monkeypatch.setattr(telemetry, name, probes.get(name, missing))

    @pytest.mark.parametrize(
        ("native", "expected"),
        [(0x8664, "x86_64"), (0xAA64, "arm64"), (0x014C, "x86"), (0x01C4, "arm"), (0x1234, None)],
    )
    def test_windows_machine_table(self, native, expected):
        assert telemetry._WINDOWS_MACHINES.get(native) == expected

    @pytest.mark.parametrize(
        ("machine", "expected"),
        [
            ("AMD64", "x86_64"),
            ("x86_64", "x86_64"),
            ("x64", "x86_64"),
            ("arm64", "arm64"),
            ("aarch64", "arm64"),
            ("i386", "x86"),
            ("i686", "x86"),
            ("x86", "x86"),
            ("armv6l", "arm"),
            ("armv7l", "arm"),
            ("riscv64", "riscv64"),
            ("", "unknown"),
            ("x86 (64), v2", "x86-64-v2"),
        ],
    )
    def test_arch_aliases(self, machine, expected):
        assert telemetry.normalize_arch(machine) == expected

    @pytest.mark.parametrize(
        ("platform_name", "expected"),
        [
            ("darwin", "macos"),
            ("win32", "windows"),
            ("cygwin", "windows"),
            ("linux", "linux"),
            ("linux2", "linux"),
            ("sun,os:5", "sun-os-5"),
        ],
    )
    def test_os_names(self, platform_name, expected):
        assert telemetry.normalize_os(platform_name) == expected

    def test_real_host_is_well_formed(self):
        assert re.fullmatch(
            r"\([a-z0-9_.-]+ [a-z0-9_.-]+; [a-z0-9_.-]+\)", telemetry.client_platform()
        )
