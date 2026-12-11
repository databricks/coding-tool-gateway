"""Component coverage of ug cloud transport and lifecycle; does not claim live inference.

The fake CLI and remote below model the Databricks CLI's documented `sandbox` output and OpenSSH
argv handling. Assertions check what the user or the Sandbox would observe, not call counts.
"""

import contextlib
import json
import os
import shlex
import signal
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from ucode import cloud, cloud_compat, cloud_probe, ui
from ucode.managed_files import OS

SSH = "/usr/bin/ssh"
SANDBOX_ALIAS = "5f2c1a9e" * 8
G_CONFIG = f"""user sandbox-agent
hostname sandbox-{SANDBOX_ALIAS}
port 22
identityfile /home/u/.ssh/sandbox/id_ed25519
hostkeyalias sandbox-{SANDBOX_ALIAS}
userknownhostsfile /home/u/.ssh/sandbox/known_hosts
stricthostkeychecking yes
proxycommand databricks sandbox ssh test-sbx --proxy --profile test
connecttimeout 900
controlpath none
"""
MODERN_PAYLOAD = {
    "protocol": 1,
    "version": "0.2.1",
    "executable": "/usr/local/bin/ug",
    "quiet_startup": True,
    "credential_available": True,
    "configured": True,
    "workspace": "https://test.cloud.databricks.com",
    "profile": "DEFAULT",
    "use_pat": True,
}


def _ok(stdout: str = "", returncode: int = 0, stderr: str = ""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class FakeCloud:
    """Fake Databricks CLI, OpenSSH and remote ug. Records what would reach the Sandbox."""

    def __init__(self, monkeypatch, tmp_path):
        self.rows: list[dict] | None = [{"name": "sandboxes/existing"}]
        self.deleted: list[str] = []
        self.created_names: list[str] = []
        self.child_commands: list[str] = []
        self.configure_commands: list[str] = []
        self.probe = dict(MODERN_PAYLOAD)
        self.probe_after_configure: dict | None = None
        self.legacy_image = False
        self.child_returncode = 0
        self.on_child = None
        self.on_probe = None
        self.credentials_missing = False
        self.transcript = "/home/sandbox-agent/.claude/projects/x/abc.jsonl\n"
        self.exec_argv: list[str] | None = None
        self.state: dict = {}
        self.spawned_or_exec: list = []

        monkeypatch.setattr(cloud, "SESSION_DIR", tmp_path / "sessions")
        monkeypatch.setattr(cloud, "load_state", lambda: self.state)
        monkeypatch.setattr(cloud.shutil, "which", lambda name: SSH if name == "ssh" else None)
        monkeypatch.setattr(cloud, "databricks_cli_path", lambda: "databricks")
        monkeypatch.setattr(
            cloud,
            "list_profile_entries",
            lambda: [{"name": "test", "host": "https://test.cloud.databricks.com"}],
        )
        monkeypatch.setattr(cloud, "apply_environment", lambda _t: None)
        monkeypatch.setattr(cloud, "ensure_cli", lambda: None)
        monkeypatch.setattr(cloud, "run", self.run)
        monkeypatch.setattr(cloud, "create_sandbox", self.create)
        monkeypatch.setattr(cloud, "exec_or_spawn", self.exec)
        monkeypatch.setattr(cloud, "_checked_clis", set())

    def create(self, t, name):
        self.created_names.append(name)
        self.rows = (self.rows or []) + [{"name": "sandboxes/test-sbx", "display_name": name}]
        return json.dumps({"name": "sandboxes/test-sbx", "display_name": name})

    def exec(self, argv):
        self.exec_argv = argv

    def run(self, args, **kwargs):
        if args[0] == "databricks":
            return self._cli(args)
        assert args[0] == SSH, args
        command = args[-1]
        if "cloud-probe" in command or "python3" in command and "credential_available" in command:
            return self._probe(command)
        if "ug configure" in command or "'configure'" in command or " configure " in command:
            self.configure_commands.append(command)
            if self.probe_after_configure is not None:
                self.probe = self.probe_after_configure
            return _ok()
        if "find " in command:
            return _ok(self.transcript)
        if "mkdir -p -- " in command:
            self.child_commands.append(command)
            if self.on_child:
                self.on_child()
            return _ok(returncode=self.child_returncode)
        return _ok()

    def _probe(self, command):
        if self.on_probe:
            self.on_probe()
        if self.legacy_image and "cloud-probe" in command:
            return _ok(returncode=2, stderr="Error: No such command 'cloud-probe'.\n")
        if self.legacy_image:
            return _ok(
                json.dumps(
                    {
                        "credential_available": not self.credentials_missing,
                        "configured": self.probe.get("configured", False),
                        "workspace": self.probe.get("workspace"),
                        "profile": self.probe.get("profile"),
                    }
                )
            )
        payload = dict(self.probe)
        payload["credential_available"] = not self.credentials_missing
        return _ok(json.dumps(payload))

    def _cli(self, args):
        if "--version" in args:
            return _ok("Databricks CLI v1.31.0\n")
        if args[-1] == "-G":
            return _ok(G_CONFIG)
        sub = args[args.index("sandbox") + 1]
        if sub == "list":
            return _ok(json.dumps(self.rows) if self.rows else "null")
        if sub == "delete":
            self.deleted.append(args[args.index("delete") + 1])
            return _ok()
        raise AssertionError(f"unexpected databricks call: {args}")

    def target(self, sandbox=None, directory="/home/sandbox-agent/project"):
        return cloud.Target("https://test.cloud.databricks.com", "test", sandbox, directory)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    return FakeCloud(monkeypatch, tmp_path)


def interactive(monkeypatch, value=True):
    monkeypatch.setattr(cloud, "_terminal_attached", lambda: value)


def invoke(*args):
    return CliRunner().invoke(cloud.app, list(args))


def remote_argv(command: str) -> list[str]:
    """The argv the remote shell runs for a launch command: `bash -lc <script>` then the words."""
    script = shlex.split(command)[2]
    return shlex.split(script.split(" && exec ", 1)[1])


def fake_endpoint(command=None, *, tty=False):
    endpoint = cloud.SSHEndpoint(
        ssh=SSH,
        user="sandbox-agent",
        hostname="sandbox-x",
        port="22",
        identity="/keys/id",
        options=(),
    )
    return endpoint.argv(command, tty=tty)


# Transport: what OpenSSH and the remote shell actually do with the command.


def test_remote_command_survives_openssh_word_join(tmp_path):
    """Scenario: prompt with spaces, quotes, $ and a newline reaches the remote ug intact.

    OpenSSH joins its remote argv with spaces and the remote shell splits it again. The launcher
    sends one quoted command, so simulate that join and run the result in a shell.
    """
    recorded = tmp_path / "argv.json"
    fake_ug = tmp_path / "ug"
    fake_ug.write_text(
        f"#!{sys.executable} -I\n"
        "import json, os, sys\n"
        f"open({str(recorded)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:],"
        " 'quiet': os.environ.get('UCODE_QUIET_STARTUP'),"
        " 'guard': os.environ.get('_UCODE_DISPATCH_ACTIVE')}))\n"
    )
    fake_ug.chmod(0o755)
    prompt = "Say \"hi\" $HOME; echo 'x' && rm -rf /nope\nnext"
    project = tmp_path / "my project"
    t = cloud.Target("https://test.cloud.databricks.com", None, None, str(project))
    command = cloud.remote_command(
        t, cloud.modern_launch_argv("claude", ["-p", prompt], t.host, str(fake_ug))
    )
    argv = fake_endpoint(command)
    joined = " ".join(argv[argv.index("sandbox-agent@sandbox-x") + 1 :])
    env = {**os.environ, "HOME": str(tmp_path)}
    result = subprocess.run(
        ["sh", "-c", joined], env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    got = json.loads(recorded.read_text())
    assert got == {
        "argv": ["claude", "--workspace", t.host, "-p", prompt],
        "quiet": "1",
        "guard": "1",
    }
    assert project.is_dir()


def test_ssh_endpoint_keeps_cli_routing_and_host_key_policy(fake):
    endpoint = cloud.ssh_endpoint(fake.target(), "test-sbx")
    argv = endpoint.argv("true", tty=False)
    assert endpoint.user == "sandbox-agent"
    assert "ProxyCommand=databricks sandbox ssh test-sbx --proxy --profile test" in argv
    assert "StrictHostKeyChecking=yes" in argv
    assert f"HostKeyAlias=sandbox-{SANDBOX_ALIAS}" in argv
    assert "UserKnownHostsFile=/home/u/.ssh/sandbox/known_hosts" in argv
    assert "ConnectTimeout=900" in argv
    assert "accept-new" not in " ".join(argv)
    assert argv[-2] == "sandbox-agent@sandbox-" + SANDBOX_ALIAS
    assert argv[-1] == "true"


@pytest.mark.parametrize(
    "replacement",
    [
        ("hostname", "bad host;name"),
        ("identityfile", "relative/key"),
        ("user", "sandbox agent"),
        ("port", "ssh"),
    ],
)
def test_ssh_endpoint_rejects_unexpected_settings(fake, monkeypatch, replacement):
    key, value = replacement
    lines = [
        f"{k} {value}" if k == key else line
        for line in G_CONFIG.splitlines()
        for k in [line.split(" ", 1)[0]]
    ]
    monkeypatch.setattr(cloud, "checked", lambda t, args: "\n".join(lines))
    with pytest.raises(RuntimeError, match="Could not resolve Sandbox SSH settings"):
        cloud.ssh_endpoint(fake.target(), "test-sbx")


def test_host_key_change_explains_strict_checking_guidance(fake, monkeypatch):
    endpoint = cloud.ssh_endpoint(fake.target(), "test-sbx")

    def changed(args, **kwargs):
        return _ok(
            returncode=255,
            stderr="@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\n",
        )

    monkeypatch.setattr(cloud, "run", changed)
    with pytest.raises(RuntimeError, match="did not connect") as error:
        cloud.remote_checked(fake.target(), endpoint, "true")
    assert "strict" in str(error.value)
    assert f"sandbox-{SANDBOX_ALIAS}" in str(error.value)


def test_remote_command_quotes_directory_and_keeps_tty_environment(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLORTERM", "truecolor")
    monkeypatch.setenv("TERM_PROGRAM", "test; $(touch /tmp/nope)")
    monkeypatch.setenv("SECRET_TOKEN", "must-not-transfer")
    monkeypatch.setattr(cloud.shutil, "get_terminal_size", lambda _: (100, 30))
    t = cloud.Target("https://test.cloud.databricks.com", None, None, "/tmp/a; touch nope")
    command = cloud.remote_command(
        t, cloud.modern_launch_argv("claude", [], t.host, "/usr/local/bin/ug"), tty=True
    )
    assert "must-not-transfer" not in command
    outer = shlex.split(command)
    assert outer[:2] == ["bash", "-lc"]
    script = outer[2]
    assert script.startswith(
        "mkdir -p -- '/tmp/a; touch nope' && cd -- '/tmp/a; touch nope' && exec "
    )
    assert "TERM_PROGRAM=test; $(touch /tmp/nope)" in script
    assert "stty rows 30 cols 100" in script
    assert "UCODE_QUIET_STARTUP=1" in script


def test_terminal_type_fallback(monkeypatch):
    monkeypatch.delenv("TERM", raising=False)
    t = cloud.Target("https://test.cloud.databricks.com", None, None, "/tmp/project")
    command = cloud.remote_command(
        t, cloud.modern_launch_argv("claude", [], t.host, "/usr/local/bin/ug"), tty=True
    )
    assert "TERM=xterm-256color" in command


def test_exit_instructions_preserve_exit_status_and_quote(tmp_path):
    marker = tmp_path / "should-not-exist"
    instructions = f"Resume: $(touch {marker})"
    result = subprocess.run(
        ["sh", "-c", cloud.with_exit_instructions("exit 7", instructions)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 7
    assert instructions in result.stderr
    assert not marker.exists()


# Launch lifecycle: Sandboxes this run creates are removed unless the agent takes them.


def test_headless_new_sandbox_runs_remote_ug_then_is_deleted(fake, monkeypatch):
    interactive(monkeypatch, False)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands and "claude" in fake.child_commands[0]
    assert "-tt" not in fake.child_commands[0]
    assert fake.deleted == ["test-sbx"]
    assert "Deleted Sandbox test-sbx" in result.output
    assert fake.exec_argv is None


def test_created_sandbox_names_are_unique_per_launch(fake, monkeypatch):
    interactive(monkeypatch, False)
    invoke("--profile", "test", "claude", "-p", "one")
    invoke("--profile", "test", "claude", "-p", "two")
    first, second = fake.created_names
    assert first != second
    for name in (first, second):
        assert name.startswith("ug-cloud-claude-")
        assert len(name) <= 256


def test_headless_child_failure_keeps_status_and_deletes_created(fake, monkeypatch):
    interactive(monkeypatch, False)
    fake.child_returncode = 7
    result = invoke("--profile", "test", "codex", "--model", "m", "exec", "hi")
    assert result.exit_code == 7
    assert fake.deleted == ["test-sbx"]


def test_reused_headless_sandbox_is_never_deleted_and_is_named(fake, monkeypatch):
    interactive(monkeypatch, False)
    result = invoke("--profile", "test", "--id", "existing", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.deleted == []
    assert "Sandbox retained: existing" in result.output
    assert "--profile test delete existing" in result.output


def test_interactive_setup_failure_deletes_created_sandbox(fake, monkeypatch):
    """H2: a failed setup before handoff must not leave a new Sandbox behind."""
    interactive(monkeypatch)
    fake.credentials_missing = True
    result = invoke("--profile", "test", "claude")
    assert result.exit_code == 1
    assert "Sandbox-provided Databricks authentication is missing" in result.output
    assert fake.deleted == ["test-sbx"]
    assert fake.exec_argv is None


def test_failed_exec_at_handoff_deletes_created_sandbox(fake, monkeypatch):
    interactive(monkeypatch)

    def exec_fails(argv):
        raise OSError("ssh: not executable")

    monkeypatch.setattr(cloud, "exec_or_spawn", exec_fails)
    result = invoke("--profile", "test", "claude")
    assert result.exit_code == 1
    assert "ssh: not executable" in result.output
    assert fake.deleted == ["test-sbx"]


def test_interactive_ctrl_c_before_handoff_deletes_created_sandbox(fake, monkeypatch):
    interactive(monkeypatch)

    def interrupt():
        raise KeyboardInterrupt

    fake.on_probe = interrupt
    result = invoke("--profile", "test", "claude")
    assert result.exit_code == 130
    assert fake.deleted == ["test-sbx"]
    assert fake.exec_argv is None


def test_interactive_failure_on_reused_sandbox_retains_it_with_commands(fake, monkeypatch):
    interactive(monkeypatch)
    fake.credentials_missing = True
    result = invoke("--profile", "test", "--id", "existing", "claude")
    assert result.exit_code == 1
    assert fake.deleted == []
    assert "Sandbox retained: existing" in result.output
    assert "Delete: ug cloud --profile test delete existing" in result.output


@pytest.mark.parametrize(
    "signum",
    [s for s in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)) if s],
)
def test_termination_signal_during_headless_run_deletes_created_sandbox(fake, monkeypatch, signum):
    """H1: SIGTERM/SIGHUP take the same cleanup path as Ctrl-C and restore the old handlers."""
    interactive(monkeypatch, False)
    before = signal.getsignal(signum)
    fake.on_child = lambda: os.kill(os.getpid(), signum)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 128 + signum
    assert fake.deleted == ["test-sbx"]
    assert signal.getsignal(signum) is before


def test_create_timeout_reconciles_by_unique_name_and_deletes(fake, monkeypatch):
    """M5: a timed-out create may still have made a Sandbox; find it by its name and remove it."""
    interactive(monkeypatch, False)

    def timed_out(t, name):
        fake.created_names.append(name)
        fake.rows = (fake.rows or []) + [{"name": "sandboxes/late-one", "display_name": name}]
        raise cloud.CreateTimedOut("timed out")

    monkeypatch.setattr(cloud, "create_sandbox", timed_out)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1
    assert "timed out" in result.output
    assert fake.deleted == ["late-one"]


def test_sandbox_named_matches_only_the_unique_display_name(fake):
    fake.rows = [
        {"name": "sandboxes/a", "display_name": "ug-cloud-claude-deadbeef"},
        {"name": "sandboxes/b", "display_name": "other"},
    ]
    assert cloud.sandbox_named(fake.target(), "ug-cloud-claude-deadbeef") == "a"
    assert cloud.sandbox_named(fake.target(), "ug-cloud-claude-00000000") is None


# Interactive handoff and resume pointer.


def test_interactive_handoff_allocates_pty_and_records_pointer(fake, monkeypatch):
    interactive(monkeypatch)
    result = invoke("--profile", "test", "claude")
    assert result.exit_code == 0, result.output
    argv = fake.exec_argv
    assert argv[0] == SSH and "-tt" in argv
    script = argv[-1]
    assert "script -q -e -c" in script
    assert "UCODE_QUIET_STARTUP=1" in script
    target = fake.target()
    saved = cloud.read_json_safe(cloud.session_path(target, "claude"))
    assert saved["sandbox"] == "test-sbx"
    assert saved["session"] in script
    assert fake.deleted == []


def test_reused_sandbox_handoff_is_retained(fake, monkeypatch):
    interactive(monkeypatch)
    invoke("--profile", "test", "--id", "existing", "codex")
    assert fake.exec_argv is not None
    assert fake.deleted == []


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_ssh_discovery_failure_preserves_previous_shortcut(fake, monkeypatch, agent):
    """An SSH setup failure must not replace a working shortcut with an unstarted session."""
    interactive(monkeypatch)
    target = fake.target(directory="/tmp/project")
    saved = {"sandbox": "previous", "session": "12345678-1234-1234-1234-123456789abc"}
    cloud.atomic_write_json(cloud.session_path(target, agent), saved)
    monkeypatch.setattr(
        cloud, "ssh_endpoint", Mock(side_effect=RuntimeError("SSH discovery failed"))
    )
    with pytest.raises(cloud.typer.Exit):
        cloud.launch(SimpleNamespace(obj=(None, "test", None, "/tmp/project"), args=[]), agent)
    assert cloud.read_json_safe(cloud.session_path(target, agent)) == saved
    assert fake.exec_argv is None


def test_default_interactive_launch_ignores_previous_session(fake, monkeypatch):
    interactive(monkeypatch)
    target = fake.target(directory="/tmp/project")
    previous = "12345678-1234-1234-1234-123456789abc"
    cloud.atomic_write_json(
        cloud.session_path(target, "claude"), {"sandbox": "existing", "session": previous}
    )
    read_saved = Mock(side_effect=AssertionError("Default launch must not read saved sessions"))
    monkeypatch.setattr(cloud, "read_json_safe", read_saved)
    cloud.launch(SimpleNamespace(obj=(None, "test", None, "/tmp/project"), args=[]), "claude")
    read_saved.assert_not_called()
    assert fake.created_names
    saved = json.loads(cloud.session_path(target, "claude").read_text())
    assert saved["sandbox"] == "test-sbx"
    assert saved["session"] != previous


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_explicit_cloud_resume_reuses_previous_session_without_creation(fake, monkeypatch, agent):
    interactive(monkeypatch)
    session = "12345678-1234-1234-1234-123456789abc"
    target = fake.target(directory="/tmp/project")
    target.resume = True
    cloud.atomic_write_json(
        cloud.session_path(target, agent), {"sandbox": "existing", "session": session}
    )
    fake.rows = [{"name": "sandboxes/existing"}]
    cloud.launch(SimpleNamespace(obj=(None, "test", None, "/tmp/project", True), args=[]), agent)
    assert fake.created_names == []
    assert fake.exec_argv is not None
    if agent == "claude":
        assert f"--resume {session}" in fake.exec_argv[-1]
    else:
        assert "resume --last" in fake.exec_argv[-1]


def test_explicit_resume_of_deleted_sandbox_fails_without_creation(fake, monkeypatch):
    interactive(monkeypatch)
    target = fake.target()
    target.resume = True
    cloud.atomic_write_json(cloud.session_path(target, "claude"), {"sandbox": "deleted"})
    fake.rows = []
    with pytest.raises(RuntimeError, match="no longer exists"):
        cloud.choose_previous(target, "claude", [], [])
    assert not cloud.session_path(target, "claude").exists()
    assert fake.created_names == []


def test_resume_after_incomplete_onboarding_fails_without_creating(fake, monkeypatch):
    interactive(monkeypatch)
    fake.transcript = ""
    fake.rows = [{"name": "sandboxes/existing"}]
    target = fake.target(directory="/tmp/project")
    target.resume = True
    cloud.atomic_write_json(
        cloud.session_path(target, "claude"),
        {"sandbox": "existing", "session": "12345678-1234-1234-1234-123456789abc"},
    )
    with pytest.raises(cloud.typer.Exit):
        cloud.launch(
            SimpleNamespace(obj=(None, "test", None, "/tmp/project", True), args=[]), "claude"
        )
    assert fake.created_names == []
    assert fake.exec_argv is None


# Workspace selection and hints.


def test_saved_workspace_with_trailing_slash_selects_saved_profile(fake):
    fake.state = {"workspace": "https://test.cloud.databricks.com/", "profile": "test"}
    t = cloud.target("https://test.cloud.databricks.com", None, None, "/tmp/project")
    assert t.profile == "test"
    assert t.key == "https://test.cloud.databricks.com"


def test_saved_custom_oauth_profile_selects_and_hints_with_it(fake):
    fake.state = {
        "workspace": "https://test.cloud.databricks.com",
        "profile": "test",
        "custom_oauth": {"profile": "test-custom-oauth"},
    }
    t = cloud.target("https://test.cloud.databricks.com", None, None, "/tmp/project")
    assert t.profile == "test-custom-oauth"
    assert cloud.ug_cloud_command(t, "delete", "x") == "ug cloud delete x"
    generic = cloud.Target("https://test.cloud.databricks.com", "test", None, "/tmp/project")
    assert cloud.ug_cloud_command(generic, "delete", "x") == "ug cloud --profile test delete x"


def test_session_key_is_normalized_across_equivalent_workspace_strings(fake):
    a = cloud.Target("https://test.cloud.databricks.com", "test", None, "/tmp/p")
    b = cloud.Target("https://test.cloud.databricks.com/", "test", None, "/tmp/p")
    assert cloud.session_path(a, "claude") == cloud.session_path(b, "claude")


def test_hints_include_profile_when_saved_state_differs(fake):
    fake.state = {"workspace": "https://other.cloud.databricks.com", "profile": "other"}
    t = fake.target()
    hint = cloud.sandbox_retained_hint(t, "test-sbx")
    assert "--profile test shell test-sbx" in hint
    assert "--profile test delete test-sbx" in hint


def test_hints_omit_selection_only_when_saved_state_matches(fake):
    fake.state = {"workspace": "https://test.cloud.databricks.com/", "profile": "test"}
    assert cloud.ug_cloud_command(fake.target(), "delete", "x") == "ug cloud delete x"


def test_resume_hint_keeps_nondefault_scope_and_save_failure_fallback(fake):
    target = cloud.Target(
        "https://other.cloud.databricks.com", "other-profile", "existing", "/custom project"
    )
    hint = cloud.resume_instructions(target, "existing", "claude", "session")
    assert "--profile other-profile --directory '/custom project' resume claude" in hint
    fallback = cloud.resume_instructions(target, "existing", "claude", "session", shortcut=False)
    assert "--id existing --directory '/custom project' claude --resume session" in fallback


def test_resume_hint_prints_once_on_exit_with_sandbox_commands(fake, monkeypatch):
    interactive(monkeypatch)
    fake.state = {"workspace": "https://test.cloud.databricks.com", "profile": "test"}
    cloud.launch(
        SimpleNamespace(obj=(None, "test", None, "/home/sandbox-agent/project"), args=[]),
        "claude",
    )
    remote = fake.exec_argv[-1]
    assert "Resume: ug cloud resume claude" in remote
    assert "Delete: ug cloud delete test-sbx" in remote
    assert remote.count("Sandbox retained: test-sbx") == 1


# Forwarded arguments and option boundaries.


def test_profile_workspace_mismatch_rejected(fake):
    result = invoke(
        "--workspace",
        "https://wrong.cloud.databricks.com",
        "--profile",
        "test",
        "claude",
        "-p",
        "hi",
    )
    assert result.exit_code == 1
    assert "does not match" in result.output
    assert fake.child_commands == []


def test_forwarded_workspace_cannot_select_another_gateway(fake):
    result = invoke("--profile", "test", "claude", "--workspace", "https://other", "-p", "hi")
    assert result.exit_code != 0
    assert "before the agent" in result.output
    assert fake.child_commands == []


def test_profile_does_not_inherit_unrelated_token(monkeypatch):
    monkeypatch.setenv("DATABRICKS_TOKEN", "not-used")
    t = cloud.Target("https://test.cloud.databricks.com", "test", None, "/tmp/project")
    assert "DATABRICKS_TOKEN" not in t.env()
    assert t.env()["DATABRICKS_CONFIG_PROFILE"] == "test"


def test_help_has_no_remote_side_effects(fake):
    assert CliRunner().invoke(cloud.app, ["--help"]).exit_code == 0
    assert fake.child_commands == [] and fake.deleted == []


def test_delete_requires_explicit_yes_to_skip_confirmation(monkeypatch, fake):
    handoff = Mock()
    monkeypatch.setattr(cloud, "exec_or_spawn", handoff)
    assert invoke("--profile", "test", "delete", "test-sbx").exit_code == 0
    assert "--auto-approve" not in handoff.call_args.args[0]
    assert invoke("--profile", "test", "delete", "test-sbx", "--yes").exit_code == 0
    assert "--auto-approve" in handoff.call_args.args[0]


@pytest.mark.parametrize("args", [["claude", "-p", "hi"], ["codex", "exec", "hi"]])
def test_cloud_resume_rejects_headless_jobs(fake, args):
    result = invoke("--profile", "test", "resume", *args)
    assert result.exit_code != 0
    assert "interactive conversations" in result.output
    assert fake.child_commands == []


def test_cloud_resume_rejects_conflicting_sandbox_selection(fake):
    result = invoke("--profile", "test", "--id", "existing", "resume", "claude")
    assert result.exit_code != 0
    assert "not both" in result.output


def test_cloud_resume_without_agent_picks_most_recent_conversation(fake, monkeypatch):
    interactive(monkeypatch)
    target = fake.target()
    cloud.atomic_write_json(
        cloud.session_path(target, "claude"),
        {"sandbox": "older", "opened_at": "2026-12-01T10:00:00+00:00"},
    )
    cloud.atomic_write_json(
        cloud.session_path(target, "codex"),
        {"sandbox": "newer", "opened_at": "2026-12-02T10:00:00+00:00"},
    )
    fake.rows = [{"name": "sandboxes/older"}, {"name": "sandboxes/newer"}]
    result = invoke("--profile", "test", "resume")
    assert result.exit_code == 0, result.output
    assert fake.created_names == []
    assert "resume --last" in fake.exec_argv[-1]


def test_cloud_resume_without_saved_conversation_explains_how_to_start(fake):
    result = invoke("--profile", "test", "resume")
    assert result.exit_code == 1
    assert "No previous cloud conversation" in result.output
    assert fake.created_names == []


def test_resume_subcommand_forwards_remaining_arguments_to_the_agent(fake, monkeypatch):
    interactive(monkeypatch)
    target = fake.target()
    cloud.atomic_write_json(cloud.session_path(target, "codex"), {"sandbox": "existing"})
    fake.rows = [{"name": "sandboxes/existing"}]
    result = invoke("--profile", "test", "resume", "codex", "--model", "m")
    assert result.exit_code == 0, result.output
    assert "resume --last --model m" in fake.exec_argv[-1]


# Deprecated spellings keep working with one warning.


def test_deprecated_sandbox_flag_selects_the_sandbox_with_a_warning(fake, monkeypatch):
    interactive(monkeypatch, False)
    monkeypatch.setattr(cloud, "_warned_deprecations", set())
    result = invoke("--profile", "test", "--sandbox", "existing", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert "--sandbox is deprecated; use --id" in result.output
    assert fake.created_names == []
    assert fake.deleted == []


def test_sandbox_after_agent_name_goes_to_the_agent(fake, monkeypatch):
    interactive(monkeypatch, False)
    monkeypatch.setattr(cloud, "_warned_deprecations", set())
    result = invoke("--profile", "test", "codex", "--sandbox", "read-only", "exec", "hi")
    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.output
    assert len(fake.created_names) == 1
    assert "--sandbox read-only exec hi" in fake.child_commands[-1]


def test_deprecated_resume_flag_still_resumes_with_a_warning(fake, monkeypatch):
    interactive(monkeypatch)
    monkeypatch.setattr(cloud, "_warned_deprecations", set())
    target = fake.target()
    cloud.atomic_write_json(cloud.session_path(target, "codex"), {"sandbox": "existing"})
    fake.rows = [{"name": "sandboxes/existing"}]
    result = invoke("--profile", "test", "--resume", "codex")
    assert result.exit_code == 0, result.output
    assert "use ug cloud resume codex" in result.output
    assert fake.created_names == []


def test_cloud_resume_is_not_silently_ignored_by_list(fake):
    result = invoke("--profile", "test", "--resume", "list")
    assert result.exit_code != 0
    assert "only supported with claude or codex" in result.output


def test_deprecated_ssh_command_opens_a_shell_with_a_warning(fake, monkeypatch):
    handoff = Mock()
    monkeypatch.setattr(cloud, "exec_or_spawn", handoff)
    monkeypatch.setattr(cloud, "_warned_deprecations", set())
    result = invoke("--profile", "test", "ssh", "test-sbx")
    assert result.exit_code == 0, result.output
    assert "use ug cloud shell" in result.output
    assert handoff.call_args.args[0][1:4] == ["sandbox", "ssh", "test-sbx"]


def test_detached_launch_not_misclassified(fake):
    result = invoke("--profile", "test", "claude", "--bg")
    assert result.exit_code != 0
    assert "not supported" in result.output
    assert fake.child_commands == []


def test_leading_passthrough_separator_is_not_a_flag(fake, monkeypatch):
    interactive(monkeypatch, False)
    result = invoke("--profile", "test", "codex", "--", "--model", "m", "exec", "hello")
    assert result.exit_code == 0, result.output
    assert "exec" in remote_argv(fake.child_commands[0])


def test_prompt_text_after_separator_is_not_rejected_as_a_nested_flag(fake, monkeypatch):
    """L4a: `--background` after `--` is prompt text, so the launch is not refused."""
    interactive(monkeypatch, False)
    result = invoke("--profile", "test", "codex", "exec", "--", "--background")
    assert result.exit_code == 0, result.output
    assert "--background" in remote_argv(fake.child_commands[0])


def test_nested_cloud_flag_before_separator_is_rejected(fake):
    result = invoke("--profile", "test", "claude", "--cloud", "-p", "hi")
    assert result.exit_code != 0
    assert "not supported" in result.output
    assert fake.child_commands == []


@pytest.mark.parametrize(
    "args",
    [
        ["--model", "example-model", "exec", "hello"],
        ["--model=example-model", "e", "hello"],
        ["-m", "example-model", "review", "--uncommitted"],
        ["-mexample-model", "exec", "hello"],
        ["-c", 'model="example-model"', "--search", "exec", "hello"],
        ["--config=model=example-model", "exec", "hello"],
        ["--profile", "exec", "--enable", "review", "exec", "hello"],
        ["--provider", "catalog.schema.provider", "--skip-preflight", "exec", "hello"],
        ["--model-location", "catalog.schema", "--disable-smart-routing", "exec", "hello"],
        ["--sandbox", "workspace-write", "--cd", "/tmp/project", "exec", "hello"],
    ],
)
def test_codex_options_before_command_keep_headless_transport(fake, monkeypatch, args):
    interactive(monkeypatch, False)
    result = invoke("--profile", "test", "codex", *args)
    assert result.exit_code == 0, result.output
    assert remote_argv(fake.child_commands[0])[-len(args) :] == args
    assert fake.deleted == ["test-sbx"]


@pytest.mark.parametrize(
    "args",
    [
        ["--model", "exec"],
        ["--model", "example-model", "Explain exec"],
        ["--profile", "review", "Explain this code"],
        ["--model", "example-model", "--", "review"],
    ],
)
def test_codex_option_values_and_prompts_do_not_become_headless_commands(fake, args):
    result = invoke("--profile", "test", "codex", *args)
    assert result.exit_code != 0
    assert "Interactive launch needs a terminal" in result.output
    assert fake.child_commands == []


@pytest.mark.parametrize(
    ("args", "command"),
    [
        (["exec", "hello"], "exec"),
        (["e", "hello"], "e"),
        (["review", "--uncommitted"], "review"),
        (["--model", "m", "exec"], "exec"),
        (["-mm", "exec"], "exec"),
        (["-cmodel=x", "resume", "--last"], "resume"),
        (["--config=model=x", "fork"], "fork"),
        (["--search", "--oss", "exec"], "exec"),
        (["--model", "exec"], None),
        (["--profile", "review", "Explain this code"], "Explain this code"),
        (["--model", "m", "--", "review"], None),
        (["--", "exec"], None),
        (["--unknown", "exec"], None),
        ([], None),
    ],
)
def test_codex_command_locates_first_native_command(args, command):
    assert cloud.codex_command(args) == command


@pytest.mark.parametrize(
    ("args", "headless"),
    [
        (["-p", "hi"], True),
        (["--print=hi"], True),
        (["--model", "opus"], False),
        # A leading separator is only a passthrough marker, so the agent still sees -p.
        (["--", "-p", "hi"], True),
        # After a prompt, `--` ends the options: a later -p is prompt text.
        (["hi", "--", "-p"], False),
    ],
)
def test_claude_print_flag_is_detected_only_before_separator(fake, monkeypatch, args, headless):
    interactive(monkeypatch, False)
    result = invoke("--profile", "test", "claude", *args)
    if headless:
        assert result.exit_code == 0, result.output
        assert fake.child_commands
    else:
        assert result.exit_code != 0
        assert fake.child_commands == []


def test_codex_terminal_hint_is_actionable_for_ambiguous_options(fake):
    result = invoke("--profile", "test", "codex", "--unknown-option", "exec")
    assert result.exit_code != 0
    assert "ug cannot tell whether an unknown option" in result.output


def test_codex_fork_does_not_overwrite_saved_resume_pointer(fake, monkeypatch):
    interactive(monkeypatch)
    target = fake.target()
    previous = {"sandbox": "previous", "session": "12345678-1234-1234-1234-123456789abc"}
    cloud.atomic_write_json(cloud.session_path(target, "claude"), previous)
    fake.rows = [{"name": "sandboxes/previous"}]
    result = invoke(
        "--profile",
        "test",
        "--id",
        "previous",
        "claude",
        "--resume",
        "12345678-1234-1234-1234-123456789abc",
        "--fork-session",
    )
    assert result.exit_code == 0, result.output
    assert cloud.read_json_safe(cloud.session_path(target, "claude")) == previous


def test_claude_fork_does_not_print_a_shortcut_with_the_original_id(fake, monkeypatch):
    interactive(monkeypatch)
    invoke(
        "--profile",
        "test",
        "--id",
        "existing",
        "claude",
        "--resume",
        "12345678-1234-1234-1234-123456789abc",
        "--fork-session",
    )
    script = fake.exec_argv[-1]
    assert "resume claude" not in script
    assert "ug cloud --profile test --id existing claude --continue" in script


# Authentication repair.


@pytest.mark.parametrize("configured", [True, False])
def test_remote_auth_repairs_only_an_unconfigured_sandbox(fake, configured):
    fake.probe = dict(MODERN_PAYLOAD, configured=configured)
    fake.probe["workspace"] = "https://test.cloud.databricks.com" if configured else None
    if not configured:
        fake.probe_after_configure = dict(MODERN_PAYLOAD)
    target = fake.target()
    endpoint = cloud.ssh_endpoint(target, "test-sbx")
    status = cloud.remote_status(target, endpoint)
    cloud.ensure_remote_auth(target, endpoint, "claude", status)
    assert bool(fake.configure_commands) is (not configured)
    if fake.configure_commands:
        assert "--profile DEFAULT --agents claude --use-pat" in fake.configure_commands[0]
        assert "local-user" not in fake.configure_commands[0]
        assert "auth login" not in fake.configure_commands[0]


def test_missing_remote_credential_blocks_agent_launch(fake):
    fake.credentials_missing = True
    target = fake.target()
    endpoint = cloud.ssh_endpoint(target, "test-sbx")
    status = cloud.remote_status(target, endpoint)
    with pytest.raises(RuntimeError, match="Remote browser login will not be started"):
        cloud.ensure_remote_auth(target, endpoint, "claude", status)
    assert fake.configure_commands == []


def test_auth_saved_for_another_workspace_is_not_overwritten(fake):
    fake.probe = dict(
        MODERN_PAYLOAD, configured=False, workspace="https://other.cloud.databricks.com"
    )
    target = fake.target()
    endpoint = cloud.ssh_endpoint(target, "test-sbx")
    status = cloud.remote_status(target, endpoint)
    with pytest.raises(RuntimeError, match="will not overwrite"):
        cloud.ensure_remote_auth(target, endpoint, "claude", status)
    assert fake.configure_commands == []


def test_auth_with_another_profile_on_same_workspace_is_left_alone(fake, capsys):
    fake.probe = dict(MODERN_PAYLOAD, configured=False, profile="OAUTH")
    target = fake.target()
    endpoint = cloud.ssh_endpoint(target, "test-sbx")
    status = cloud.remote_status(target, endpoint)
    cloud.ensure_remote_auth(target, endpoint, "claude", status)
    assert fake.configure_commands == []
    assert "different profile or authentication mode" in capsys.readouterr().out


def test_failed_remote_auth_repair_does_not_proceed(fake):
    fake.probe = dict(MODERN_PAYLOAD, configured=False, workspace=None)
    target = fake.target()
    endpoint = cloud.ssh_endpoint(target, "test-sbx")
    status = cloud.remote_status(target, endpoint)
    with pytest.raises(RuntimeError, match="did not save"):
        cloud.ensure_remote_auth(target, endpoint, "claude", status)


# Remote startup: modern probe, quiet mode, compatibility path, and version skew.


def test_modern_sandbox_starts_with_quiet_startup_and_absolute_ug(fake, monkeypatch):
    interactive(monkeypatch)
    invoke("--profile", "test", "claude")
    script = fake.exec_argv[-1]
    assert "UCODE_QUIET_STARTUP=1" in script
    assert "/usr/local/bin/ug" in script
    assert "python3" not in script


def test_legacy_image_uses_compatibility_probe_and_adapter(fake, monkeypatch, capsys):
    interactive(monkeypatch, False)
    fake.legacy_image = True
    fake.probe = dict(MODERN_PAYLOAD, configured=True)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    command = fake.child_commands[0]
    assert "python3 -c" in command
    assert "UCODE_QUIET_STARTUP" not in command
    assert "predates ug cloud-probe" in result.output


def test_legacy_image_saved_for_another_workspace_is_not_overwritten(fake, monkeypatch):
    interactive(monkeypatch, False)
    fake.legacy_image = True
    fake.probe = dict(
        MODERN_PAYLOAD, configured=False, workspace="https://other.cloud.databricks.com"
    )
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1
    assert "will not overwrite" in result.output
    assert fake.configure_commands == []


@pytest.mark.parametrize(
    ("state", "workspace", "profile"),
    [
        (
            {"workspace": "https://other.cloud.databricks.com", "profile": "DEFAULT"},
            "https://other.cloud.databricks.com",
            "DEFAULT",
        ),
        ({"workspace": None, "profile": None}, None, None),
    ],
)
def test_legacy_probe_reports_saved_workspace_and_tolerates_null(
    monkeypatch, tmp_path, capsys, state, workspace, profile
):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".databrickscfg").write_text(
        "[DEFAULT]\nhost = https://test.cloud.databricks.com\ntoken = dapi-secret-value-0123456789\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("ucode.state.load_state", lambda: state)
    argv = cloud_compat.legacy_probe_argv("https://test.cloud.databricks.com")
    monkeypatch.setattr(sys, "argv", ["-c", *argv[3:]])
    exec(compile(argv[2], "<legacy-probe>", "exec"), {})
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "credential_available": True,
        "configured": False,
        "workspace": workspace,
        "profile": profile,
    }


def test_unreadable_probe_output_is_reported_as_version_skew(fake, monkeypatch):
    target = fake.target()
    endpoint = cloud.ssh_endpoint(target, "test-sbx")
    monkeypatch.setattr(cloud, "remote_run", lambda t, e, c: _ok("not json"))
    with pytest.raises(RuntimeError, match="Upgrade ug in the Sandbox image"):
        cloud.remote_status(target, endpoint)


def test_newer_protocol_warns_without_blocking(fake, monkeypatch, capsys):
    interactive(monkeypatch)
    fake.probe = dict(MODERN_PAYLOAD, protocol=cloud_probe.PROBE_PROTOCOL + 1)
    result = invoke("--profile", "test", "claude")
    assert result.exit_code == 0, result.output
    assert "newer cloud protocol" in result.output


def test_cloud_probe_reports_readiness_without_credentials(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".databrickscfg").write_text(
        "[DEFAULT]\nhost = https://test.cloud.databricks.com\ntoken = dapi-secret-value-0123456789\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(
        cloud_probe,
        "load_state",
        lambda: {
            "workspace": "https://test.cloud.databricks.com",
            "profile": "DEFAULT",
            "use_pat": True,
        },
    )
    payload = cloud_probe.status("https://test.cloud.databricks.com")
    assert payload["configured"] is True
    assert payload["credential_available"] is True
    assert payload["protocol"] == cloud_probe.PROBE_PROTOCOL
    assert "dapi-secret-value" not in json.dumps(payload)


def test_legacy_detection_only_matches_unknown_cloud_probe(fake):
    assert cloud_compat.is_legacy_image("Error: No such command 'cloud-probe'.")
    assert not cloud_compat.is_legacy_image("Error: No such command 'other'.")


def test_quiet_startup_hides_status_but_keeps_warnings(monkeypatch, capsys):
    monkeypatch.setenv(ui.QUIET_STARTUP_ENV, "1")
    ui.print_success("Unity Gateway connected")
    ui.print_note("Using your settings")
    ui.print_section("Launching Claude")
    ui.print_warning("Review your MCP configuration.")
    ui.print_err("Authentication failed")
    output = capsys.readouterr()
    assert "connected" not in output.out and "Using your settings" not in output.out
    assert "Launching" not in output.out
    assert "Review your MCP configuration." in output.out
    assert "Authentication failed" in output.err


def test_quiet_startup_keeps_the_budget_recommendation(monkeypatch, capsys):
    from ucode import cli

    monkeypatch.setenv(ui.QUIET_STARTUP_ENV, "1")
    recommendation = {
        "current_spend": 450.0,
        "effective_threshold": 500.0,
        "agent": "claude",
        "model": "databricks-claude-sonnet",
    }
    cli._print_budget_panel(recommendation, "claude")
    out = capsys.readouterr().out
    assert "90%" in out and "databricks-claude-sonnet" in out
    assert "Launching" not in out


def test_quiet_startup_is_not_inherited_by_the_agent(tmp_path):
    """The agent's shell, and any ug run in it, must not inherit quiet startup."""
    script = (
        "import os, sys\n"
        "from ucode import ui\n"
        "assert ui.is_quiet_startup()\n"
        "assert ui.QUIET_STARTUP_ENV not in os.environ\n"
        "sys.exit(0)\n"
    )
    env = {**os.environ, ui.QUIET_STARTUP_ENV: "1"}
    result = subprocess.run(
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr


def test_status_spinner_is_interactive_only(fake, monkeypatch):
    spinner = Mock(side_effect=lambda message: contextlib.nullcontext())
    monkeypatch.setattr(cloud.ui, "spinner", spinner)
    interactive(monkeypatch, False)
    invoke("--profile", "test", "claude", "-p", "hi")
    assert spinner.call_args_list == []
    interactive(monkeypatch)
    invoke("--profile", "test", "claude")
    messages = [call.args[0] for call in spinner.call_args_list]
    assert "Creating Sandbox..." in messages


# Sandbox creation, CLI support and error surfaces.


def test_quota_rejection_stops_retries_and_hides_debug_secrets(monkeypatch):
    import time

    processes = []

    def start(args, **kwargs):
        assert "--debug" in args
        code = (
            "import sys,time; "
            "print('Authorization: secret-test-value', file=sys.stderr, flush=True); "
            "print('RESOURCE_EXHAUSTED: Cannot create sandboxes because it would exceed "
            "the configured limit of 200.', file=sys.stderr, flush=True); time.sleep(60)"
        )
        process = subprocess.Popen([sys.executable, "-c", code], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(cloud, "popen", start)
    monkeypatch.setattr(cloud, "databricks_cli_path", lambda: "databricks")
    t = cloud.Target("https://test.cloud.databricks.com", None, None, "/tmp/project")
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="configured limit: 200") as error:
        cloud.create_sandbox(t, "ug-cloud-claude-abcdef12")
    assert "secret-test-value" not in str(error.value)
    assert time.monotonic() - started < 10
    assert processes[0].poll() is not None


def test_create_failure_shows_redacted_cli_error_line(monkeypatch):
    code = (
        "import sys; print('DEBUG Authorization: Bearer dapi0123456789abcdef0123', file=sys.stderr);"
        "print('Error: failed to create sandbox: workspace rejected the request', file=sys.stderr);"
        "sys.exit(1)"
    )
    monkeypatch.setattr(
        cloud,
        "popen",
        lambda args, **kwargs: subprocess.Popen([sys.executable, "-c", code], **kwargs),
    )
    monkeypatch.setattr(cloud, "databricks_cli_path", lambda: "databricks")
    t = cloud.Target("https://test.cloud.databricks.com", None, None, "/tmp/project")
    with pytest.raises(RuntimeError, match="workspace rejected the request") as error:
        cloud.create_sandbox(t, "ug-cloud-claude-abcdef12")
    assert "dapi0123456789abcdef0123" not in str(error.value)


def test_create_success_returns_json(monkeypatch):
    monkeypatch.setattr(cloud, "databricks_cli_path", lambda: "databricks")
    monkeypatch.setattr(
        cloud,
        "popen",
        lambda args, **kwargs: subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import json; print(json.dumps(dict(name='sandboxes/created')))",
            ],
            **kwargs,
        ),
    )
    t = cloud.Target("https://test.cloud.databricks.com", None, None, "/tmp/project")
    assert json.loads(cloud.create_sandbox(t, "ug-cloud-claude-abcdef12")) == {
        "name": "sandboxes/created"
    }


@pytest.mark.parametrize(
    ("version", "ok"),
    [
        ("Databricks CLI v1.28.0", False),
        ("Databricks CLI v1.29.0", True),
        ("Databricks CLI v1.31.0", True),
    ],
)
def test_cli_version_gate_names_the_minimum(monkeypatch, version, ok):
    monkeypatch.setattr(cloud, "databricks_cli_path", lambda: "databricks")
    monkeypatch.setattr(cloud, "_checked_clis", set())
    monkeypatch.setattr(cloud, "run", Mock(return_value=_ok(version + "\n")))
    if ok:
        cloud.ensure_cli()
    else:
        with pytest.raises(RuntimeError, match="Upgrade it to 1.29.0"):
            cloud.ensure_cli()


def test_windows_is_rejected_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(cloud, "current_os", lambda: OS.WINDOWS)
    monkeypatch.setattr(cloud, "load_state", lambda: {})
    monkeypatch.setattr(cloud.shutil, "which", lambda _: SSH)
    with pytest.raises(RuntimeError, match="not supported on Windows"):
        cloud.target("https://test.cloud.databricks.com", None, None, "/tmp/project")


def test_invalid_sandbox_id_is_rejected_before_any_call(fake):
    with pytest.raises(RuntimeError, match="Invalid Sandbox ID"):
        cloud.target("https://test.cloud.databricks.com", "test", "bad id", "/tmp/project")


def test_list_and_shell_stay_on_the_profile(monkeypatch, fake):
    handoff = Mock()
    monkeypatch.setattr(cloud, "exec_or_spawn", handoff)
    assert invoke("--profile", "test", "list").exit_code == 0
    assert handoff.call_args.args[0][:3] == ["databricks", "sandbox", "list"]
    assert "-p" in handoff.call_args.args[0]


def test_sandbox_row_name_must_have_the_sandboxes_prefix():
    assert cloud.sandbox_id({"name": "sandboxes/abc-123"}) == "abc-123"
    assert cloud.sandbox_id({"name": "abc"}) is None
    assert cloud.sandbox_id({"name": "sandboxes/bad id"}) is None
    assert cloud.sandbox_id(None) is None
