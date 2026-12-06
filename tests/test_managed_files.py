"""Tests for managed settings without real ``sudo`` or ``/etc`` writes."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import ucode.agents.claude as claude_agent
import ucode.config_io as config_io
from ucode import managed_files

_REAL_SUDO_REPLACE = managed_files._sudo_replace
# Captured before the autouse ``_supported`` fixture pins the module attribute to True.
_REAL_MANAGED_FILES_SUPPORTED = managed_files.managed_files_supported
_REAL_WINDOWS_REPLACE = managed_files._windows_replace
_REAL_SUBPROCESS_RUN = managed_files.subprocess_cross_os.run
_REAL_SUDO_NEEDS_PASSWORD = managed_files._sudo_needs_password
_REAL_CLAUDE_MANAGED_SETTINGS_PATH = claude_agent._managed_settings_path


def test_inherited_product_selectors_do_not_change_unit_test_defaults():
    names = (
        "UG_SKIP_OS_SETTINGS",
        "UG_LAUNCH_WRITE_OS_SETTINGS",
        "ENABLE_CUSTOM_OAUTH_FROM_CLI",
        "UG_NO_POOLED_HTTP",
        "UG_ROUTE_VALIDATION",
        "UG_WORKSPACE",
    )
    present = [name for name in names if name in os.environ]
    assert not present, f"Inherited selectors were not isolated: {present}"


def test_unit_selector_isolation_with_contaminated_parent_environment():
    env = dict(os.environ)
    for name in ("UG_TEST_SHARD", "UG_TEST_SHARD_REPORT", "PYTEST_ADDOPTS"):
        env.pop(name, None)
    env.update(
        UG_SKIP_OS_SETTINGS="1",
        UG_LAUNCH_WRITE_OS_SETTINGS="1",
        ENABLE_CUSTOM_OAUTH_FROM_CLI="1",
        UG_NO_POOLED_HTTP="1",
        UG_ROUTE_VALIDATION="1",
        UG_WORKSPACE="https://test.invalid",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-n",
            "0",
            "-q",
            f"{__file__}::test_inherited_product_selectors_do_not_change_unit_test_defaults",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(autouse=True)
def _reset_dry_run():
    config_io.set_dry_run(False)
    yield
    config_io.set_dry_run(False)


@pytest.fixture(autouse=True)
def _supported(monkeypatch):
    # Pin platform support on so tests are deterministic on any host.
    monkeypatch.setattr(managed_files, "managed_files_supported", lambda: True)
    monkeypatch.setattr(managed_files.sys.stdin, "isatty", lambda: True)
    # These tests cover the sudo writer; on a Windows host the elevated-write path would run
    # instead. Not pinned elsewhere: the real worker shell picks cp flags from the host OS.
    if managed_files.current_os() is managed_files.OS.WINDOWS:
        monkeypatch.setattr(managed_files, "current_os", lambda: managed_files.OS.LINUX)


@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    path = tmp_path / "managed-backups"
    monkeypatch.setattr(managed_files, "MANAGED_BACKUP_DIR", path)
    monkeypatch.setattr(managed_files, "MANAGED_BACKUP_MANIFEST_PATH", path / "manifest.json")
    return path


class TestSudoReplace:
    def test_shell_allowlist_matches_python_targets(self):
        """The shell worker's quoted allowlist must mirror _SUDO_REPLACE_TARGETS exactly."""
        body = managed_files._SUDO_REPLACE_SCRIPT.split("target_is_allowed() {", 1)[1].split(
            "\n}", 1
        )[0]
        shell_entries = set(re.findall(r'"(linux|macos):([^"]+)"', body))
        python_entries = {
            # These are fixed Unix paths; compare via as_posix so Windows'
            # backslash separators in str(Path) don't break the match.
            (os_enum.value, path.as_posix())
            for os_enum, paths in managed_files._SUDO_REPLACE_TARGETS.items()
            for path in paths
        }
        assert shell_entries == python_entries


@pytest.mark.skipif(sys.platform == "win32", reason="The managed writer is Unix-only")
class TestManagedWorkerShell:
    @pytest.mark.parametrize("existing", [False, True])
    def test_real_shell_enforces_workspace_policy_permissions(self, tmp_path, existing):
        source = tmp_path / "source.json"
        source.write_text('{"workspace":"https://ws","config":{"spec_version":1}}\n')
        parent = tmp_path / "unitygateway"
        parent.mkdir(mode=0o700)
        target = parent / "managed-settings.json"
        if existing:
            target.write_text("old policy")
            target.chmod(0o600)
        ownership_log = tmp_path / "ownership.log"
        script = managed_files._SUDO_REPLACE_SCRIPT.replace(
            "/etc/unitygateway/managed-settings.json", str(target)
        )
        shim = """
chown() {
    printf '%s\\n' "$*" >> "$UG_TEST_CHOWN_LOG"
}
"""
        script = script.replace('\ncase "$mode" in', shim + '\ncase "$mode" in')
        result = subprocess.run(
            [
                "/bin/sh",
                "-c",
                script,
                "policy-test",
                "once",
                managed_files.current_os().value,
                str(source),
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            env={
                **os.environ,
                "SUDO_UID": str(os.getuid()),
                "UG_TEST_CHOWN_LOG": str(ownership_log),
            },
        )
        assert result.returncode == 0, result.stderr
        assert target.read_text() == source.read_text()
        assert target.stat().st_mode & 0o777 == 0o644
        assert parent.stat().st_mode & 0o777 == 0o755
        assert f"0:0 {parent}" in ownership_log.read_text()
        assert len(ownership_log.read_text().splitlines()) >= 2

    @pytest.mark.parametrize(
        ("changed", "neighbor"), [(False, False), (True, False), (False, True)]
    )
    def test_real_shell_removes_only_matching_workspace_policy(self, tmp_path, changed, neighbor):
        source = tmp_path / "expected.json"
        source.write_text("old policy")
        policy_dir = tmp_path / "unitygateway"
        policy_dir.mkdir()
        target = policy_dir / "managed-settings.json"
        target.write_text("new policy" if changed else "old policy")
        if neighbor:
            (policy_dir / "other").write_text("not ours")
        script = managed_files._SUDO_REPLACE_SCRIPT.replace(
            "/etc/unitygateway/managed-settings.json", str(target)
        )
        result = subprocess.run(
            [
                "/bin/sh",
                "-c",
                script,
                "policy-test",
                "remove",
                managed_files.current_os().value,
                str(source),
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "SUDO_UID": str(os.getuid())},
        )
        if changed:
            assert result.returncode != 0
            assert target.read_text() == "new policy"
        else:
            assert result.returncode == 0, result.stderr
            assert not target.exists()
            # The emptied folder goes too; one holding anything else stays.
            assert policy_dir.exists() == neighbor

    @pytest.mark.parametrize("failed_step", ["", "metadata", "content", "rename"])
    def test_real_shell_preserves_file_on_failed_step(self, tmp_path, failed_step):
        """Exercise the actual shell protocol without sudo, using only temporary files."""
        source = tmp_path / "source.json"
        source.write_text("final settings\n", encoding="utf-8")
        target = tmp_path / "managed_config.toml"
        target.write_text("original settings\n", encoding="utf-8")
        target.chmod(0o640)
        # Unit-only relocation: production still accepts only its fixed machine-wide targets.
        script = managed_files._SUDO_REPLACE_SCRIPT.replace(
            "/etc/codex/managed_config.toml", str(target)
        )
        inject_failure = r"""
cp() {
    case "$UG_TEST_FAILED_STEP:$1" in
        metadata:-p|metadata:--preserve=all) return 71 ;;
        content:/*) return 72 ;;
    esac
    command cp "$@"
}
mv() {
    [ "$UG_TEST_FAILED_STEP" != rename ] || return 73
    command mv "$@"
}
"""
        script = script.replace('\ncase "$mode" in', inject_failure + '\ncase "$mode" in')
        request = " ".join(
            [
                "REPLACE",
                "1",
                managed_files._encode_worker_arg(str(source)),
                managed_files._encode_worker_arg(str(target)),
            ]
        )
        result = subprocess.run(
            ["/bin/sh", "-c", script, "worker-test", "session", managed_files.current_os().value],
            input=request + "\nQUIT\n",
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "SUDO_UID": str(os.getuid()), "UG_TEST_FAILED_STEP": failed_step},
        )
        assert result.returncode == 0, result.stderr
        if failed_step:
            fields = result.stdout.rstrip().split(" ", 3)
            assert fields[:2] == ["ERROR", "1"], result.stdout
            assert int(fields[2]) == {"metadata": 71, "content": 72, "rename": 73}[failed_step]
            assert "update failed during" in base64.b64decode(fields[3]).decode()
            assert target.read_text(encoding="utf-8") == "original settings\n"
        else:
            assert result.stdout == "OK 1\n"
            assert target.read_text(encoding="utf-8") == "final settings\n"
        assert target.stat().st_mode & 0o777 == 0o640
        assert not list(tmp_path.glob(".managed_config.toml.ucode.*"))

    @pytest.mark.parametrize("missing_parents", [0, 1, 2])
    def test_real_shell_creates_missing_file(self, tmp_path, missing_parents):
        """The new-file branch installs content, mode, and (root) ownership from scratch."""
        source = tmp_path / "source.json"
        source.write_text("managed settings\n", encoding="utf-8")
        created = [tmp_path / "codex", tmp_path / "codex" / "nested"][:missing_parents]
        parent = created[-1] if created else tmp_path
        target = parent / "managed_config.toml"
        chown_log = tmp_path / "chown.log"
        # Unit-only relocation: production still accepts only its fixed machine-wide targets.
        script = managed_files._SUDO_REPLACE_SCRIPT.replace(
            "/etc/codex/managed_config.toml", str(target)
        )
        # chown 0:0 needs root; log the calls instead, leaving chmod/mkdir/cp/mv real.
        shim_chown = r"""
chown() {
    printf '%s\n' "$*" >> "$UG_TEST_CHOWN_LOG"
    return 0
}
"""
        script = script.replace('\ncase "$mode" in', shim_chown + '\ncase "$mode" in')
        # A restrictive umask must not leave any created folder unreadable to the agents.
        script = "umask 027\n" + script
        request = " ".join(
            [
                "REPLACE",
                "1",
                managed_files._encode_worker_arg(str(source)),
                managed_files._encode_worker_arg(str(target)),
            ]
        )
        result = subprocess.run(
            ["/bin/sh", "-c", script, "worker-test", "session", managed_files.current_os().value],
            input=request + "\nQUIT\n",
            capture_output=True,
            text=True,
            timeout=10,
            env={
                **os.environ,
                "SUDO_UID": str(os.getuid()),
                "UG_TEST_CHOWN_LOG": str(chown_log),
            },
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == "OK 1\n"
        assert target.read_text(encoding="utf-8") == "managed settings\n"
        assert target.stat().st_mode & 0o777 == 0o644
        for folder in created:
            assert folder.stat().st_mode & 0o777 == 0o755
        expected_chown_calls = [f"0:0 {parent}"] if created else []
        chown_calls = chown_log.read_text(encoding="utf-8").splitlines()
        assert chown_calls[: len(expected_chown_calls)] == expected_chown_calls
        assert len(chown_calls) == len(expected_chown_calls) + 1
        staging_owner, _, staging_arg = chown_calls[-1].partition(" ")
        assert staging_owner == "0:0"
        staging_path = Path(staging_arg)
        assert staging_path.parent == parent
        assert staging_path.name.startswith(".managed_config.toml.ucode.")
        assert not list(parent.glob(".managed_config.toml.ucode.*"))


class TestManagedFileLifecycle:
    def test_version_only_user_agent_difference_is_not_a_conflict(self):
        existing = {"h": {"User-Agent": "ucode/1.0 codex/0.1"}, "a": 1}
        desired = {"h": {"User-Agent": "ucode/1.1 codex/unknown"}, "a": 1}

        assert managed_files.managed_file_conflicts(existing, desired, [["h"], ["a"]]) == []
        assert managed_files.managed_file_conflicts(existing, {**desired, "a": 2}, [["a"]]) == ["a"]

    @pytest.mark.parametrize(
        ("value", "masked"),
        [
            ({"User-Agent": "ucode/0.1.0 claude/2.1.288"}, {"User-Agent": "ucode/* claude/*"}),
            ({"user-agent": "ucode/0.1.0+abc codex/unknown"}, {"user-agent": "ucode/* codex/*"}),
            (
                {"h": "a: 1\nUser-Agent: ucode/1 claude/2\nb: 2"},
                {"h": "a: 1\nUser-Agent: ucode/* claude/*\nb: 2"},
            ),
            ({"User-Agent": "admin-agent/9"}, {"User-Agent": "admin-agent/9"}),
            # Outside a User-Agent header the same text is a real value and compares exactly.
            ({"mcp": {"args": ["ucode/1 claude/2"]}}, {"mcp": {"args": ["ucode/1 claude/2"]}}),
            ({"h": "X-Client: ucode/1 claude/2"}, {"h": "X-Client: ucode/1 claude/2"}),
            ({"x": [True, 1]}, {"x": [True, 1]}),
        ],
    )
    def test_mask_user_agent_versions_masks_only_ug_version_tokens(self, value, masked):
        assert managed_files.mask_user_agent_versions(value) == masked

    @pytest.mark.parametrize(
        ("user_agent", "token"),
        [
            ("ucode/1.0 claude/2.1", "claude/2.1"),
            ("ucode/1.0 claude/2.1 (macos; arm64)", "claude/2.1"),
            ("ucode/1.0 claude/2.1 (windows; x86_64)", "claude/2.1"),
            ("ucode/1.0 claude/2.1 (macos 15.1; arm64)", "claude/2.1"),
            ("ucode/1.0 claude/2.1 (linux ubuntu-24.04; x86_64)", "claude/2.1"),
            ("ucode/1.0 claude/2.1 (anything, new: fields; v2)", "claude/2.1"),
            ("ucode/1.0 claude/2.1 (a (nested))", None),
            ("ucode/1.0 claude/2.1 (macos; arm64) extra", None),
            ("ucode/1.0 codex/2.1 (macos; arm64)", None),
        ],
    )
    def test_ug_agent_token_accepts_optional_platform_suffix(self, user_agent, token):
        assert managed_files.ug_agent_token(user_agent, "claude") == token

    @pytest.mark.parametrize(
        "user_agent",
        [
            "ucode/0.9 claude/2.1",
            "ucode/1.0 claude/2.2 (macos; arm64)",
            "ucode/1.0 claude/2.2 (linux; x86_64)",
            "ucode/1.0 claude/2.2 (macos 15.1; arm64)",
        ],
    )
    def test_platform_suffix_is_masked_with_the_versions(self, user_agent):
        masked = managed_files.mask_user_agent_versions({"User-Agent": user_agent})
        assert masked == {"User-Agent": "ucode/* claude/*"}
        header = managed_files.mask_user_agent_versions({"h": f"a: 1\nUser-Agent: {user_agent}"})
        assert header == {"h": "a: 1\nUser-Agent: ucode/* claude/*"}

    def test_ug_upgrade_adding_platform_suffix_is_not_a_conflict(self):
        # A file written by an older ug (no suffix) must not force a sudo rewrite on upgrade.
        existing = {"h": {"User-Agent": "ucode/1.0 codex/0.1"}, "a": 1}
        desired = {"h": {"User-Agent": "ucode/1.1 codex/0.1 (macos; arm64)"}, "a": 1}

        assert managed_files.managed_file_conflicts(existing, desired, [["h"], ["a"]]) == []
        assert managed_files.managed_file_conflicts(desired, existing, [["h"], ["a"]]) == []
        assert managed_files.managed_file_conflicts(existing, {**desired, "a": 2}, [["a"]]) == ["a"]

    def test_verified_check_uses_fingerprint(self, tmp_path):
        path = tmp_path / "managed.json"
        path.write_text("current", encoding="utf-8")
        state: dict = {}
        managed_files.mark_managed_file_verified(state, "claude", path)

        assert managed_files.managed_file_is_verified(state, "claude", path) is True
        path.write_text("changed-content", encoding="utf-8")
        assert managed_files.managed_file_is_verified(state, "claude", path) is False


class TestSemanticEqual:
    @pytest.mark.parametrize(
        "left,right,expected",
        [
            ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True),  # mapping order ignored
            ({"a": 1}, {"a": 1, "b": 2}, False),  # extra key
            ({"a": 1}, {"a": 2}, False),
            ([1, 2, 3], [1, 2, 3], True),
            ([1, 2, 3], [3, 2, 1], False),  # array order significant
            ([1, 2], [1, 2, 3], False),
            (True, 1, False),  # bool never equals int
            (1, True, False),
            (False, 0, False),
            (True, True, True),
            (1, 1.0, False),  # int never equals float
            (1, 1, True),
            ("1", 1, False),
            ("x", "x", True),
            (None, None, True),
            (None, 0, False),
            ({"x": [{"k": True}]}, {"x": [{"k": True}]}, True),  # nested
            ({"x": [{"k": True}]}, {"x": [{"k": 1}]}, False),  # nested bool vs int
        ],
    )
    def test_scalars_and_containers(self, left, right, expected):
        assert managed_files.is_semantically_equal(left, right) is expected

    def test_nan_floats_compare_equal(self):
        # A config that already holds a NaN must not be rewritten on every launch.
        assert managed_files.is_semantically_equal(float("nan"), float("nan")) is True
        assert managed_files.is_semantically_equal({"x": float("nan")}, {"x": float("nan")}) is True
        assert managed_files.is_semantically_equal(float("nan"), 1.0) is False

    def test_unwraps_tomlkit_values(self):
        import tomlkit

        doc = tomlkit.parse('b = true\ni = 1\n[t]\nk = "v"\n')
        assert (
            managed_files.is_semantically_equal(doc, {"b": True, "i": 1, "t": {"k": "v"}}) is True
        )
        # A parsed-TOML bool still never equals an int.
        assert managed_files.is_semantically_equal(doc, {"b": 1, "i": 1, "t": {"k": "v"}}) is False


class TestPerUserPaths:
    def _roots(self, monkeypatch, tmp_path):
        home = tmp_path / "profiles" / "me"
        home.mkdir(parents=True)
        monkeypatch.setattr(managed_files.Path, "home", classmethod(lambda cls: home))
        monkeypatch.setattr(
            managed_files.system_cross_os, "user_profiles_dir", lambda: tmp_path / "profiles"
        )
        shared = tmp_path / "usr" / "local" / "bin"
        shared.mkdir(parents=True)
        return home, shared
