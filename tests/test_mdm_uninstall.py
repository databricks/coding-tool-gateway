"""Component tests for scripts/mdm/macos-uninstall.sh, never running as root."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts/mdm/macos-uninstall.sh"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell component tests")


def _executable(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\nset -eu\n" + body)
    path.chmod(0o755)


def _run_sourced(
    snippet: str, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f"source {shlex.quote(str(SCRIPT))}\n{snippet}"],
        capture_output=True,
        text=True,
        env=env,
    )


def test_syntax_check() -> None:
    res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_help_describes_purge_scope() -> None:
    res = subprocess.run([str(SCRIPT), "--help"], capture_output=True, text=True)
    assert res.returncode == 0
    assert "--purge-agent-settings" in res.stdout
    assert "user-authored" in res.stdout
    assert "machine-managed" in res.stdout


def test_jamf_positional_args_and_empty_params() -> None:
    res = subprocess.run(
        [str(SCRIPT), "/", "MacBook-Pro", "alice", "", "--help"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "Usage:" in res.stdout


def test_user_rejects_option_token() -> None:
    res = subprocess.run(
        [str(SCRIPT), "--user", "--dry-run"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2


def test_conflicting_user_and_all_users_rejected() -> None:
    res = subprocess.run(
        [str(SCRIPT), "--user", "alice", "--all-users"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    assert "not both" in res.stderr


def test_non_root_rejected() -> None:
    if os.geteuid() == 0:
        pytest.skip("running as root")
    res = subprocess.run([str(SCRIPT), "--dry-run"], capture_output=True, text=True)
    assert res.returncode == 1
    assert "root" in res.stderr


def test_strip_rc_block_valid_dry_run_and_malformed(tmp_path: Path) -> None:
    rc = tmp_path / "zshrc"
    original = (
        "# before\n"
        "# BEGIN unity-gateway (managed by MDM)\n"
        "alias claude='UG_SKIP_OS_SETTINGS=1 ug claude'\n"
        "# END unity-gateway\n"
        "# after\n"
    )
    rc.write_text(original)

    dry = _run_sourced(f"dry_run=1; strip_rc_block {shlex.quote(str(rc))}")
    assert dry.returncode == 0
    assert "[dry run] Strip unity-gateway block" in dry.stdout
    assert rc.read_text() == original

    live = _run_sourced(f"dry_run=0; strip_rc_block {shlex.quote(str(rc))}")
    assert live.returncode == 0
    assert rc.read_text() == "# before\n# after\n"

    for name, bad in [
        ("unclosed", "# a\n# BEGIN unity-gateway\nalias claude=x\n"),
        ("unmatched", "# a\n# END unity-gateway\n"),
        ("nested", "# BEGIN unity-gateway\n# BEGIN unity-gateway\n# END unity-gateway\n"),
    ]:
        bad_rc = tmp_path / name
        bad_rc.write_text(bad)
        res = _run_sourced(
            f"dry_run=0; strip_rc_block {shlex.quote(str(bad_rc))}; echo warnings=$warnings"
        )
        assert res.returncode == 0
        assert "Malformed unity-gateway markers" in res.stderr
        assert "warnings=1" in res.stdout
        assert bad_rc.read_text() == bad


def test_resolve_user_home_handles_spaces(tmp_path: Path) -> None:
    mocks = tmp_path / "mocks"
    mocks.mkdir()
    _executable(
        mocks / "dscacheutil",
        "printf 'name: jane\\ndir: /Users/Jane Doe\\nshell: /bin/zsh\\n'\n",
    )
    res = _run_sourced(
        f'PATH={shlex.quote(str(mocks))}:$PATH; printf "[%s]" "$(resolve_user_home jane)"'
    )
    assert res.returncode == 0
    assert res.stdout == "[/Users/Jane Doe]"


def test_remove_blocks_linked_parent_and_warns_on_rm_failure(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    target = real_dir / "keep.txt"
    target.write_text("keep")
    link_dir = tmp_path / "linked"
    link_dir.symlink_to(real_dir)

    res = _run_sourced(f"remove {shlex.quote(str(link_dir / 'keep.txt'))}; echo warnings=$warnings")
    assert res.returncode == 0
    assert "linked parent" in res.stderr
    assert "warnings=1" in res.stdout
    assert target.exists()

    # Failure in rm must warn and continue instead of aborting under set -e.
    fail_file = tmp_path / "busy.txt"
    fail_file.write_text("busy")
    mocks = tmp_path / "mocks"
    mocks.mkdir()
    _executable(mocks / "rm", "exit 1\n")
    res2 = _run_sourced(
        f"PATH={shlex.quote(str(mocks))}:$PATH\n"
        f"remove {shlex.quote(str(fail_file))}\n"
        'echo "continued warnings=$warnings"\n'
    )
    assert res2.returncode == 0
    assert "Could not remove" in res2.stderr
    assert "continued warnings=1" in res2.stdout


def test_remove_owned_desktop_plist_checks_ownership(tmp_path: Path) -> None:
    mocks = tmp_path / "mocks"
    mocks.mkdir()
    owned_plist = tmp_path / "owned.plist"
    owned_plist.write_text("owned")
    foreign_plist = tmp_path / "foreign.plist"
    foreign_plist.write_text("foreign")

    _executable(
        mocks / "plutil",
        f'if [ "$6" = {shlex.quote(str(owned_plist))} ]; then\n'
        '  printf "/Library/Application Support/UnityGateway/claude-desktop-mdm/ug"\n'
        "else\n"
        '  printf "/opt/other-mdm/helper"\n'
        "fi\n",
    )

    res_owned = _run_sourced(
        f"PATH={shlex.quote(str(mocks))}:$PATH\n"
        f"remove_owned_desktop_plist {shlex.quote(str(owned_plist))}\n"
    )
    assert res_owned.returncode == 0
    assert not owned_plist.exists()

    res_foreign = _run_sourced(
        f"PATH={shlex.quote(str(mocks))}:$PATH\n"
        f"remove_owned_desktop_plist {shlex.quote(str(foreign_plist))}\n"
        'echo "warnings=$warnings"\n'
    )
    assert res_foreign.returncode == 0
    assert foreign_plist.exists()
    assert "does not belong to Unity Gateway" in res_foreign.stderr
    assert "warnings=1" in res_foreign.stdout


def test_sandboxed_main_user_failure_does_not_trigger_machine_fallback(tmp_path: Path) -> None:
    """One user failing ug revert keeps their ~/.ucode without triggering machine fallback."""
    root = tmp_path / "fs"
    alice_home = root / "Users/alice"
    (alice_home / ".ucode").mkdir(parents=True)
    (alice_home / ".ucode/state.json").write_text("{}")
    (alice_home / ".codex").mkdir(parents=True)
    (alice_home / ".codex/ucode.config.toml").write_text("ug")
    (alice_home / ".codex/config.toml").write_text("user")

    shared_claude = root / "Library/Application Support/ClaudeCode"
    shared_claude.mkdir(parents=True)
    (shared_claude / "managed-settings.json").write_text('{"admin": true}')
    (shared_claude / "ucode-plugins").mkdir()
    etc_ug = root / "etc/unitygateway"
    etc_ug.mkdir(parents=True)
    (etc_ug / "agents-state.json").write_text("{}")
    (etc_ug / "managed-settings.json").write_text("{}")
    (root / "var/root/.ucode").mkdir(parents=True)
    (root / "etc/codex").mkdir(parents=True)
    (root / "etc/codex/requirements.toml").write_text("admin = true\n")
    (root / "usr/local/bin").mkdir(parents=True)

    # Redirect absolute system paths in a copy of the script to tmp_path/fs.
    patched = SCRIPT.read_text()
    for path_prefix in ("/Users/", "/Library/", "/etc/", "/var/root", "/usr/local/"):
        patched = patched.replace(path_prefix, str(root) + path_prefix)
    test_script = tmp_path / "macos-uninstall-sandbox.sh"
    test_script.write_text(patched)
    test_script.chmod(0o755)

    mocks = tmp_path / "mocks"
    mocks.mkdir()
    _executable(
        mocks / "id", 'if [ "$1" = -u ] && [ "$#" -eq 1 ]; then echo 0; else echo 502; fi\n'
    )
    _executable(mocks / "dscacheutil", f"printf 'name: alice\\ndir: {alice_home}\\n'\n")
    _executable(mocks / "launchctl", "exit 1\n")
    _executable(mocks / "pkgutil", "exit 1\n")
    _executable(mocks / "plutil", "exit 1\n")

    # Root ug succeeds; user ug fails (simulated via overridden user_command + trusted_binary).
    snippet = f"""
source {shlex.quote(str(test_script))}
PATH={shlex.quote(str(mocks))}:$PATH
trusted_binary() {{ [ "$1" = {shlex.quote(str(root / "usr/local/bin/ug"))} ]; }}
user_command() {{
  local u=$1 h=$2; shift 2
  case "$*" in
    *"ug revert"*) return 1 ;;
    *"uv tool"*) return 0 ;;
    *) HOME="$h" "$@" ;;
  esac
}}
main --user alice
"""
    _executable(root / "usr/local/bin/ug", "exit 0\n")

    res = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", snippet], capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    # Alice's ~/.ucode kept because her revert failed; sidecar removed; user config preserved.
    assert (alice_home / ".ucode/state.json").exists()
    assert not (alice_home / ".codex/ucode.config.toml").exists()
    assert (alice_home / ".codex/config.toml").exists()
    # Machine revert succeeded, so shared admin policy was NOT touched and /var/root/.ucode was cleaned.
    assert (shared_claude / "managed-settings.json").exists()
    assert (root / "etc/codex/requirements.toml").exists()
    assert not (root / "var/root/.ucode").exists()
    assert not (etc_ug / "agents-state.json").exists()
    assert "Keeping " in res.stderr and ".ucode" in res.stderr


def test_sandboxed_machine_fallback_preserves_shared_policy_and_recovery_state(
    tmp_path: Path,
) -> None:
    """When machine revert cannot run, fallback keeps shared policy files and agents-state.json."""
    root = tmp_path / "fs"
    shared_claude = root / "Library/Application Support/ClaudeCode"
    shared_claude.mkdir(parents=True)
    (shared_claude / "managed-settings.json").write_text('{"admin": true}')
    (shared_claude / "ucode-plugins").mkdir()
    etc_ug = root / "etc/unitygateway"
    etc_ug.mkdir(parents=True)
    (etc_ug / "agents-state.json").write_text('{"version": 1}')
    (etc_ug / "managed-settings.json").write_text("{}")
    (root / "var/root/.ucode").mkdir(parents=True)
    (root / "var/root/.ucode/state.json").write_text("{}")
    (root / "etc/codex").mkdir(parents=True)
    (root / "etc/codex/requirements.toml").write_text("admin = true\n")
    (root / "etc/codex/ug-model-catalog.json").write_text("{}")
    (root / "usr/local/bin").mkdir(parents=True)

    patched = SCRIPT.read_text()
    for path_prefix in ("/Users/", "/Library/", "/etc/", "/var/root", "/usr/local/"):
        patched = patched.replace(path_prefix, str(root) + path_prefix)
    test_script = tmp_path / "macos-uninstall-sandbox.sh"
    test_script.write_text(patched)
    test_script.chmod(0o755)

    mocks = tmp_path / "mocks"
    mocks.mkdir()
    _executable(mocks / "id", "echo 0\n")
    _executable(mocks / "stat", "echo root\n")
    _executable(mocks / "pkgutil", "exit 1\n")

    snippet = f"""
source {shlex.quote(str(test_script))}
PATH={shlex.quote(str(mocks))}:$PATH
trusted_binary() {{ return 1; }}
main
"""
    res = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", snippet], capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    # Shared policy files and recovery state preserved.
    assert (shared_claude / "managed-settings.json").exists()
    assert (root / "etc/codex/requirements.toml").exists()
    assert (etc_ug / "agents-state.json").exists()
    assert (root / "var/root/.ucode/state.json").exists()
    # Strictly ug-owned files removed.
    assert not (shared_claude / "ucode-plugins").exists()
    assert not (root / "etc/codex/ug-model-catalog.json").exists()
    assert not (etc_ug / "managed-settings.json").exists()
    assert "Leaving shared policy file" in res.stderr


def test_sandboxed_dry_run_leaves_files_and_purge_runs_vscode_before_sweep(tmp_path: Path) -> None:
    """Dry-run modifies nothing; purge invokes code CLI before deleting extension directories."""
    root = tmp_path / "fs"
    alice_home = root / "Users/alice"
    ext_dir = alice_home / ".vscode/extensions/databricks.unity-gateway-1.0.0"
    ext_dir.mkdir(parents=True)
    (alice_home / ".ucode").mkdir(parents=True)
    (alice_home / ".codex").mkdir(parents=True)
    (alice_home / ".codex/config.toml").write_text("user")
    shared_claude = root / "Library/Application Support/ClaudeCode"
    shared_claude.mkdir(parents=True)
    (shared_claude / "managed-settings.json").write_text('{"admin": true}')
    (root / "usr/local/bin").mkdir(parents=True)
    _executable(root / "usr/local/bin/ug", "exit 0\n")

    patched = SCRIPT.read_text()
    for path_prefix in ("/Users/", "/Library/", "/etc/", "/var/root", "/usr/local/"):
        patched = patched.replace(path_prefix, str(root) + path_prefix)
    test_script = tmp_path / "macos-uninstall-sandbox.sh"
    test_script.write_text(patched)
    test_script.chmod(0o755)

    mocks = tmp_path / "mocks"
    mocks.mkdir()
    _executable(
        mocks / "id", 'if [ "$1" = -u ] && [ "$#" -eq 1 ]; then echo 0; else echo 502; fi\n'
    )
    _executable(mocks / "dscacheutil", f"printf 'name: alice\\ndir: {alice_home}\\n'\n")
    _executable(mocks / "launchctl", "exit 1\n")
    _executable(mocks / "pkgutil", "exit 1\n")
    _executable(mocks / "plutil", "exit 1\n")
    _executable(
        mocks / "code",
        f"[ -d {shlex.quote(str(ext_dir))} ] || exit 99\nexit 0\n",
    )

    dry_snippet = f"""
source {shlex.quote(str(test_script))}
PATH={shlex.quote(str(mocks))}:$PATH
trusted_binary() {{ [ "$1" = {shlex.quote(str(root / "usr/local/bin/ug"))} ]; }}
main --dry-run --purge-agent-settings --user alice
"""
    dry = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", dry_snippet], capture_output=True, text=True
    )
    assert dry.returncode == 0, dry.stderr
    assert (alice_home / ".codex/config.toml").exists()
    assert (shared_claude / "managed-settings.json").exists()
    assert ext_dir.exists()

    purge_snippet = f"""
source {shlex.quote(str(test_script))}
PATH={shlex.quote(str(mocks))}:$PATH
trusted_binary() {{ return 1; }}
user_command() {{
  local u=$1 h=$2; shift 2
  case "$*" in
    *"ug revert"*) return 1 ;;
    *"uv tool"*) return 0 ;;
    *) HOME="$h" PATH="{mocks}:$PATH" "$@" ;;
  esac
}}
main --purge-agent-settings --skip-revert --user alice
"""
    purge = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", purge_snippet], capture_output=True, text=True
    )
    assert purge.returncode == 0, purge.stderr
    assert not (alice_home / ".codex/config.toml").exists()
    assert not (shared_claude / "managed-settings.json").exists()
    assert not ext_dir.exists()
