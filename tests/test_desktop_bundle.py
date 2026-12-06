"""Root organization-plugin publication for macOS MDM, using the packaged shell worker."""

import json
import os

import pytest

from tests.test_desktop_marketplace import desktop_environment
from ucode import managed_files

_REAL_SUDO_REPLACE = managed_files._sudo_replace


@pytest.fixture
def system_source(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("macOS MDM publication uses a POSIX shell")
    run = managed_files.subprocess_cross_os.run
    path = desktop_environment(tmp_path, monkeypatch, "macos").parent / "org-plugins/ug"
    monkeypatch.setattr(managed_files, "claude_desktop_org_plugin_path", lambda: path)
    native_cli = managed_files.subprocess_cross_os.run

    def run_command(argv, **kwargs):
        if argv[1:2] == ["plugin"]:
            return native_cli(argv, **kwargs)
        return run(argv, **kwargs)

    monkeypatch.setattr(managed_files.subprocess_cross_os, "run", run_command)
    # Run the packaged shell on Linux/macOS without sudo, with only target/OS adapters changed.
    platform = "macos" if os.uname().sysname == "Darwin" else "linux"
    script = managed_files._SUDO_REPLACE_SCRIPT.replace(
        "macos:/Library/Application Support/Claude/org-plugins/ug",
        f"{platform}:{path}",
    )
    if platform == "linux":
        script = script.replace("/usr/bin/stat -f %u", "stat -c %u")
    files = {
        managed_files.CLAUDE_DESKTOP_POLICY_PATH: tmp_path / "machine/policy.plist",
        managed_files.CLAUDE_DESKTOP_MDM_ROOT / "ug": tmp_path / "machine/mdm/ug",
        managed_files.CLAUDE_DESKTOP_MDM_ROOT / "otel-headers.sh": tmp_path
        / "machine/mdm/otel-headers.sh",
    }
    for original, temporary in files.items():
        script = script.replace(f"macos:{original}", f"{platform}:{temporary}")
    monkeypatch.setitem(
        managed_files._SUDO_REPLACE_TARGETS, managed_files.OS.MACOS, frozenset(files.values())
    )
    monkeypatch.setattr(managed_files, "_sudo_command", lambda *args: list(args))
    monkeypatch.setattr(managed_files, "_sudo_replace", _REAL_SUDO_REPLACE)
    script = script.replace('\ncase "$mode" in', '\nchown() { :; }\ncase "$mode" in')
    script = script.replace(
        '\ncase "$mode" in',
        """
mv() {
case "$1" in
    */new)
        if [ "${UG_TEST_BUNDLE_FAIL:-}" = rename ]; then return 73; fi ;;
esac
command mv "$@"
}
case "$mode" in""",
    )

    monkeypatch.setattr(
        managed_files,
        "_sudo_replace_command",
        lambda mode, *args, **kwargs: [
            "/usr/bin/env",
            f"SUDO_UID={os.getuid()}",
            "/bin/sh",
            "-c",
            script,
            "bundle-test",
            mode,
            platform,
            *args,
        ],
    )
    return path


def _source(tmp_path):
    source = tmp_path / "organization-plugin"
    (source / ".claude-plugin").mkdir(parents=True)
    (source / ".claude-plugin/plugin.json").write_text(
        json.dumps({"name": "ug", "version": "1.0.0", "installationPreference": "required"})
    )
    (source / "version.json").write_text(json.dumps({"version": "1.0.0"}))
    skill = source / "skills/review"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Review carefully")
    (skill / "image.bin").write_bytes(b"\x00\xff\x80")
    script = skill / "run.sh"
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    return source
