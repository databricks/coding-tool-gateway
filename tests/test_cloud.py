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

from ucode import cli as cli_mod
from ucode import cloud, cloud_compat, cloud_probe, ui
from ucode import managed_config as managed_config_mod
from ucode.constants import UG_FORCE_AGENT_CONFIG_ENV_VAR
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


WORKSPACE = MODERN_PAYLOAD["workspace"]


def _ok(stdout: str = "", returncode: int = 0, stderr: str = ""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def coding_agent_config(
    *, update_time: str = "2026-12-01T09:00:00Z", agents=("CODING_AGENT_CLAUDE_CODE",)
) -> dict:
    """A CodingAgentConfig in the wire shape the workspace listing returns."""
    return {
        "update_time": update_time,
        "enabled_agents": [{"agent": agent, "config": {}} for agent in agents],
    }


def receipt_for(raw: dict) -> dict:
    """The receipt the workspace policy produces. The Sandbox reports the same one when it matches."""
    return managed_config_mod.policy_receipt(
        WORKSPACE, managed_config_mod.normalize_managed_config(raw)
    )


def remote_receipt(**overrides) -> dict:
    """A receipt as the Sandbox's ug reports it, for a configuration that is not this machine's."""
    return {
        "workspace": WORKSPACE,
        "update_time": "2026-11-01T00:00:00Z",
        "sha": "0123456789ab",
        "source": "machine",
    } | overrides


def plain(text: str) -> str:
    """Terminal output with wrapping collapsed, so assertions read sentences, not line breaks."""
    return " ".join(text.split())


class FakeCloud:
    """Fake Databricks CLI, OpenSSH and remote ug. Records what would reach the Sandbox."""

    def __init__(self, monkeypatch, tmp_path):
        self.rows: list[dict] | None = [{"name": "sandboxes/existing"}]
        self.deleted: list[str] = []
        self.created_names: list[str] = []
        self.child_commands: list[str] = []
        self.probe_commands: list[str] = []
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
        # The workspace's listing for this machine's identity; None means no managed config.
        self.local_listing: list[dict] = []

        monkeypatch.setattr(managed_config_mod, "get_databricks_token", lambda *_a: "token")
        monkeypatch.setattr(
            managed_config_mod,
            "fetch_databricks_token_without_reauth",
            lambda *_a: "token",
        )
        monkeypatch.setattr(
            managed_config_mod,
            "resolve_managed_coding_agent_config",
            lambda *_a, **_kw: (None, "HTTP 404 Not Found"),
        )
        monkeypatch.setattr(
            managed_config_mod,
            "fetch_managed_coding_agent_configs",
            lambda *_a, **_kw: (list(self.local_listing), None),
        )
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
        self.probe_commands.append(command)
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


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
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


# Coding agent configuration: a Sandbox must apply the workspace config this machine applies.


def _sandbox_reports(fake, *, cac=None, cac_error=None, protocol=2):
    fake.probe = dict(MODERN_PAYLOAD, protocol=protocol, cac=cac, cac_error=cac_error)


def test_matching_configs_launch_and_print_the_receipt(fake, monkeypatch):
    """Scenario: this machine and the Sandbox apply the same workspace config; `ug cloud claude -p`.
    Expected: the agent runs in the Sandbox and the output names the matched revision."""
    raw = coding_agent_config()
    fake.local_listing = [raw]
    _sandbox_reports(fake, cac=receipt_for(raw))
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands
    assert "Sandbox applied coding agent config" in plain(result.output)
    assert "matches local" in plain(result.stderr)
    assert "matches local" not in result.stdout
    assert receipt_for(raw)["sha"] in result.output


def test_mismatched_configs_refuse_before_the_agent_and_delete_the_owned_sandbox(fake):
    """Scenario: the Sandbox applies a config that differs from this machine's.
    Expected: the agent never starts, both revisions are shown, and the Sandbox this run created is
    deleted."""
    local = coding_agent_config()
    fake.local_listing = [local]
    _sandbox_reports(fake, cac=remote_receipt())
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.child_commands == []
    assert fake.deleted == ["test-sbx"]
    output = plain(result.output)
    assert "Launch refused before the agent started" in output
    assert receipt_for(local)["sha"] in result.output
    assert "0123456789ab" in result.output
    assert "Per-identity overrides" in output


def test_mismatch_on_a_reused_sandbox_refuses_and_keeps_it(fake):
    """Scenario: the same mismatch against a Sandbox selected with --id.
    Expected: refused before the agent; the Sandbox is retained with its commands, not deleted."""
    fake.local_listing = [coding_agent_config()]
    _sandbox_reports(fake, cac=remote_receipt())
    result = invoke("--profile", "test", "--id", "existing", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.child_commands == []
    assert fake.deleted == []
    assert "Sandbox retained: existing" in result.output


def test_sandbox_applying_no_config_is_refused_when_this_machine_applies_one(fake):
    """Scenario: the workspace config reaches this machine but the Sandbox's ug applies none.
    Expected: refused before the agent; the reason says the Sandbox applies none."""
    fake.local_listing = [coding_agent_config()]
    _sandbox_reports(fake, cac=None)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.child_commands == []
    assert "the Sandbox applies none" in plain(result.output)


def test_unreadable_sandbox_config_is_refused_when_this_machine_applies_one(fake):
    """Scenario: the Sandbox's ug cannot read the workspace config, but this machine can.
    Expected: refused before the agent, with the Sandbox's read error shown."""
    fake.local_listing = [coding_agent_config()]
    _sandbox_reports(fake, cac=None, cac_error="HTTP 503 Service Unavailable")
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.child_commands == []
    assert "HTTP 503 Service Unavailable" in result.output


def test_unreadable_sandbox_config_warns_when_this_machine_applies_none(fake):
    """Scenario: neither side has a config for this identity, but the Sandbox's read failed.
    Expected: the launch proceeds with a warning that the Sandbox was not verified."""
    fake.local_listing = []
    _sandbox_reports(fake, cac=None, cac_error="HTTP 503 Service Unavailable")
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands
    assert "could not read its coding agent config" in plain(result.output)


def test_sandbox_config_is_reported_when_this_machine_applies_none(fake):
    """Scenario: the Sandbox applies a workspace config and this machine applies none.
    Expected: the launch proceeds with a warning naming the Sandbox's revision."""
    raw = coding_agent_config()
    fake.local_listing = []
    _sandbox_reports(fake, cac=receipt_for(raw))
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands
    assert "this machine applies none" in plain(result.output)


def test_no_config_on_either_side_launches_without_a_receipt(fake):
    """Scenario: neither this machine nor the Sandbox has a managed config.
    Expected: the launch proceeds and no receipt line is printed."""
    fake.local_listing = []
    _sandbox_reports(fake, cac=None)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands
    assert "coding agent config" not in plain(result.output)


def test_protocol_one_sandbox_is_refused_when_this_machine_applies_a_config(fake):
    """Scenario: an image whose ug predates the receipt, with a workspace config on this machine.
    Expected: refused before the agent, since the Sandbox cannot show it applies the same config."""
    fake.local_listing = [coding_agent_config()]
    fake.probe = dict(MODERN_PAYLOAD)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.child_commands == []
    assert "cannot report its config" in plain(result.output)


def test_protocol_one_sandbox_still_launches_without_a_local_config(fake):
    """Scenario: an older image and no workspace config on this machine.
    Expected: the launch proceeds unchanged on the modern startup path."""
    fake.local_listing = []
    fake.probe = dict(MODERN_PAYLOAD)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands
    assert "/usr/local/bin/ug" in fake.child_commands[0]


def test_config_applied_during_sandbox_setup_is_the_one_verified(fake):
    """Scenario: the Sandbox is unconfigured, so its setup writes its config before the check.
    Expected: the receipt compared is the one the configured Sandbox reports, and it matches."""
    raw = coding_agent_config()
    fake.local_listing = [raw]
    fake.probe = dict(MODERN_PAYLOAD, protocol=2, configured=False, workspace=None, cac=None)
    fake.probe_after_configure = dict(
        MODERN_PAYLOAD, protocol=2, configured=True, cac=receipt_for(raw)
    )
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.configure_commands
    assert "matches local" in plain(result.output)


def test_local_policy_newer_than_this_build_stops_before_any_sandbox(fake):
    """Scenario: the workspace publishes a config this ug cannot read.
    Expected: refused with the spec error, and no Sandbox is created."""
    raw = {**coding_agent_config(), "spec_version": managed_config_mod.MAX_SPEC_VERSION + 1}
    fake.local_listing = [raw]
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.created_names == []
    assert "spec_version" in result.output


def test_agent_the_config_does_not_enable_is_refused_before_any_sandbox(fake):
    """Scenario: the workspace enables only Codex and the user runs `ug cloud claude`.
    Expected: refused before a Sandbox is created, with the same guidance as a local launch."""
    fake.local_listing = [coding_agent_config(agents=("CODING_AGENT_CODEX",))]
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.created_names == []
    assert "doesn't enable Claude" in plain(result.output)


def _install_policy(workspace: str, raw: dict | None = None) -> None:
    """Install this machine's policy for ``workspace``, as `ug configure` does for the machine."""
    path = managed_config_mod.MANAGED_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"workspace": workspace, "config": raw or coding_agent_config()}),
        encoding="utf-8",
    )


def test_workspace_guard_refuses_another_installed_workspace_before_any_sandbox(fake):
    """Scenario: this machine's policy is installed for another workspace, and the launch targets
    this one. Expected: refused before a Sandbox is created, naming the installed workspace."""
    installed = "https://installed.cloud.databricks.com"
    _install_policy(installed)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.created_names == []
    assert f"This machine is managed for {installed}" in plain(result.output)


def test_explicit_workspace_conflicting_with_installed_policy_is_refused(fake):
    """Scenario: `--workspace` names a workspace other than the one this machine is managed for.
    Expected: refused before a Sandbox is created, as `ug claude --workspace` is refused."""
    _install_policy(WORKSPACE)
    result = invoke("--workspace", "https://other.cloud.databricks.com", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.created_names == []
    assert f"This machine is managed for {WORKSPACE}" in plain(result.output)


def test_saved_workspace_that_differs_from_the_installed_policy_follows_the_installed_one(fake):
    """Scenario: the saved selection names a workspace other than the installed policy's, and the
    launch names none. Expected: the launch targets the installed workspace, with the note
    `ug claude` prints, and no Sandbox is created for the stale one."""
    raw = coding_agent_config()
    fake.state = {"workspace": "https://saved.cloud.databricks.com"}
    _install_policy(WORKSPACE, raw)
    fake.local_listing = [raw]
    _sandbox_reports(fake, cac=receipt_for(raw))
    result = invoke("claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert f"{WORKSPACE}" in fake.probe_commands[0]
    assert "saved.cloud.databricks.com" not in fake.probe_commands[0]
    assert (
        f"This machine is managed for {WORKSPACE}; switching your workspace from "
        "https://saved.cloud.databricks.com" in plain(result.output)
    )


def test_installed_workspace_is_used_when_nothing_is_saved(fake):
    """Scenario: this machine has a policy installed and no saved workspace, and the launch names
    none. Expected: the installed workspace is used, as a first `ug claude` launch uses it."""
    raw = coding_agent_config()
    fake.state = {}
    _install_policy(WORKSPACE, raw)
    fake.local_listing = [raw]
    _sandbox_reports(fake, cac=receipt_for(raw))
    result = invoke("claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert WORKSPACE in fake.probe_commands[0]
    assert "switching your workspace" not in plain(result.output)


def test_force_agent_config_reaches_the_sandbox_probe_and_launch(fake, monkeypatch):
    """Scenario: the user opts in to opt-in configs locally with UG_FORCE_AGENT_CONFIG.
    Expected: the Sandbox's probe and launch both see the same setting."""
    monkeypatch.setenv(UG_FORCE_AGENT_CONFIG_ENV_VAR, "1")
    fake.local_listing = []
    _sandbox_reports(fake, cac=None)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert f"{UG_FORCE_AGENT_CONFIG_ENV_VAR}=1" in fake.probe_commands[0]
    assert f"{UG_FORCE_AGENT_CONFIG_ENV_VAR}=1" in fake.child_commands[0]


def test_force_agent_config_is_not_sent_when_unset(fake, monkeypatch):
    monkeypatch.delenv(UG_FORCE_AGENT_CONFIG_ENV_VAR, raising=False)
    fake.local_listing = []
    _sandbox_reports(fake, cac=None)
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert UG_FORCE_AGENT_CONFIG_ENV_VAR not in fake.child_commands[0]


def test_receipt_and_fail_open_notice_stay_visible_under_quiet_startup(monkeypatch, capsys):
    """Scenario: a Sandbox's ug runs with quiet startup, and this workspace publishes no config.
    Expected: the receipt line still prints on the status stream, and the fail-open notice prints
    as a warning."""
    monkeypatch.setenv(ui.QUIET_STARTUP_ENV, "1")
    ui.print_receipt("Coding agent config: none")
    cli_mod._note_no_managed_config()
    output = capsys.readouterr()
    assert "Coding agent config: none" in output.out
    assert "No managed coding agent config found; using your own settings" in output.out


def test_fail_open_notice_is_a_note_outside_quiet_startup(monkeypatch, capsys):
    monkeypatch.delenv(ui.QUIET_STARTUP_ENV, raising=False)
    cli_mod._note_no_managed_config()
    assert "No managed coding agent config found" in capsys.readouterr().out


def _probe_home(monkeypatch, tmp_path, *, token: bool = True) -> None:
    home = tmp_path / "probe-home"
    home.mkdir(exist_ok=True)
    body = "token = dapi-secret-value-0123456789\n" if token else ""
    (home / ".databrickscfg").write_text(f"[DEFAULT]\nhost = {WORKSPACE}\n{body}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(
        cloud_probe,
        "load_state",
        lambda: {"workspace": WORKSPACE, "profile": "DEFAULT", "use_pat": True},
    )


def test_probe_reports_the_applied_config_and_keeps_stdout_a_single_json_object(
    fake, monkeypatch, tmp_path, capsys
):
    """Scenario: the Sandbox's ug reads a saved config while the live read fails and warns.
    Expected: the probe reports the saved config's receipt, and its prints go to stderr."""
    _probe_home(monkeypatch, tmp_path)
    raw = coding_agent_config()
    managed_config_mod.save_managed_state(WORKSPACE, raw)
    monkeypatch.setattr(
        managed_config_mod,
        "fetch_managed_coding_agent_configs",
        lambda *_a, **_kw: ([], "HTTP 503 Service Unavailable"),
    )
    payload = json.loads(cloud_probe.probe_json(WORKSPACE))
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Could not read your managed configuration" in captured.err
    assert payload["cac"]["sha"] == receipt_for(raw)["sha"]
    assert payload["cac_error"] is None
    assert payload["protocol"] == cloud_probe.PROBE_PROTOCOL == 2


def test_probe_without_the_sandbox_credential_reads_no_token(fake, monkeypatch, tmp_path):
    """Scenario: the Sandbox has no service-mounted credential.
    Expected: the probe does not look up a token (which could start a browser login) and says why."""
    _probe_home(monkeypatch, tmp_path, token=False)
    monkeypatch.setattr(
        managed_config_mod,
        "get_databricks_token",
        lambda *_a: pytest.fail("the probe must not look up a token without a credential"),
    )
    payload = cloud_probe.status(WORKSPACE)
    assert payload["cac"] is None
    assert "authentication is missing" in payload["cac_error"]


def test_probe_reports_a_policy_newer_than_this_build_as_an_error(fake, monkeypatch, tmp_path):
    """Scenario: the workspace publishes a config newer than the Sandbox's ug supports.
    Expected: the probe reports an error rather than a receipt, so the launcher refuses."""
    _probe_home(monkeypatch, tmp_path)
    raw = {**coding_agent_config(), "spec_version": managed_config_mod.MAX_SPEC_VERSION + 1}
    fake.local_listing = [raw]
    payload = cloud_probe.status(WORKSPACE)
    assert payload["cac"] is None
    assert "newer Unity Gateway" in payload["cac_error"]


def test_remote_status_parses_only_a_receipt_with_a_sha(fake):
    good = cloud._status({"protocol": 2, "cac": remote_receipt(), "cac_error": None})
    assert good.cac is not None and good.cac_error is None
    malformed = cloud._status({"protocol": 2, "cac": {"update_time": "x"}, "cac_error": ""})
    assert malformed.cac is None and malformed.cac_error is None


def test_probe_reports_an_expired_credential_without_starting_a_login(fake, monkeypatch, tmp_path):
    """Scenario: the Sandbox's credential is present but expired, so the probe's token read fails.
    Expected: the probe reports `credential expired`, and never reaches for a browser login."""
    _probe_home(monkeypatch, tmp_path)

    def expired(_ws, _profile):
        raise RuntimeError("token expired")

    monkeypatch.setattr(managed_config_mod, "fetch_databricks_token_without_reauth", expired)
    monkeypatch.setattr(
        managed_config_mod,
        "get_databricks_token",
        lambda *_a: pytest.fail("the probe must not start a login"),
    )
    payload = cloud_probe.status(WORKSPACE)
    assert payload["cac"] is None
    assert payload["cac_error"] == "credential expired"


def test_expired_sandbox_credential_refuses_when_this_machine_applies_a_config(fake):
    """Scenario: the Sandbox reports an expired credential and this machine applies a config.
    Expected: refused before the agent, with the reason shown."""
    fake.local_listing = [coding_agent_config()]
    _sandbox_reports(fake, cac=None, cac_error="credential expired")
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 1, result.output
    assert fake.child_commands == []
    assert "credential expired" in plain(result.output)


def test_expired_sandbox_credential_warns_when_this_machine_applies_none(fake):
    """Scenario: the Sandbox's credential expired and this machine applies no config.
    Expected: the launch proceeds with a warning that the Sandbox was not verified."""
    fake.local_listing = []
    _sandbox_reports(fake, cac=None, cac_error="credential expired")
    result = invoke("--profile", "test", "claude", "-p", "hi")
    assert result.exit_code == 0, result.output
    assert fake.child_commands
    assert "credential expired" in plain(result.output)
